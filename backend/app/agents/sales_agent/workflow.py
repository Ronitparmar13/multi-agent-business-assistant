"""Sales lead workflow service connecting extraction, scoring, and persistence.

Separation of responsibilities:
- Low-level ``extract_lead()`` never touches the database.
- ``score_lead_data_completeness()`` and ``score_lead_qualification()`` remain
  pure, deterministic, and separate.
- This module enforces trusted actor authorization, rejects failed/unusable
  extractions, persists accepted leads via ``lead_repository``, handles
  idempotency safely, and never sets ``LeadStatus.QUALIFIED`` automatically.

Transaction ownership stays with the caller: SQL writes execute inside a
savepoint (``session.begin_nested()``) and flush without committing the outer
session. Database failures raise ``SalesPersistenceError`` and never report
false success.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.agents.sales_agent.auth import (
    DEFAULT_SALES_AUTHORIZER,
    ActorContext,
    SalesAuthorizer,
)
from app.agents.sales_agent.extraction import extract_lead
from app.agents.sales_agent.qualification import (
    LeadQualificationResult,
    build_persisted_scoring_payload,
    recalculate_lead_scoring_with_provenance,
    score_lead_qualification,
)
from app.agents.sales_agent.schemas import (
    LEAD_FIELD_NAMES,
    SOURCE_MAX_LENGTH,
    LeadExtractionResult,
    LeadFields,
    normalize_whitespace,
)
from app.agents.sales_agent.scoring import (
    LeadDataCompletenessResult,
    score_lead_data_completeness,
)
from app.database.lead_repository import (
    LeadVersionConflictError,
    create_lead,
    get_lead,
    get_lead_by_idempotency_key,
    list_leads,
    update_lead,
)
from app.database.models import Lead, LeadStatus
from app.schemas.agent import AgentRequest

ExtractFn = Callable[[str], Awaitable[LeadExtractionResult]]


class SalesPersistenceError(RuntimeError):
    """Sanitized database failure raised instead of reporting false success."""


class PersistedLeadSnapshot(BaseModel):
    """Serializable snapshot of a canonical ``Lead`` row."""

    model_config = ConfigDict(extra="forbid")

    id: str
    workspace_id: str
    contact_name: str | None = None
    contact_email: str | None = None
    contact_phone: str | None = None
    company: str | None = None
    interest: str | None = None
    budget: str | None = None
    timeline: str | None = None
    lead_score: float | None = None
    scoring_breakdown: dict[str, Any] | None = None
    status: str
    source: str | None = None
    idempotency_key: str | None = None
    version: int = 1
    created_at: datetime | None = None
    updated_at: datetime | None = None

    @classmethod
    def from_orm_lead(cls, lead: Lead) -> PersistedLeadSnapshot:
        return cls(
            id=lead.id,
            workspace_id=lead.workspace_id,
            contact_name=lead.contact_name,
            contact_email=lead.contact_email,
            contact_phone=lead.contact_phone,
            company=lead.company,
            interest=lead.interest,
            budget=lead.budget,
            timeline=lead.timeline,
            lead_score=lead.lead_score,
            scoring_breakdown=(
                dict(lead.scoring_breakdown)
                if lead.scoring_breakdown is not None
                else None
            ),
            status=lead.status,
            source=lead.source,
            idempotency_key=lead.idempotency_key,
            version=lead.version,
            created_at=lead.created_at,
            updated_at=lead.updated_at,
        )


class LeadWorkflowResult(BaseModel):
    """Outcome of processing a validated extraction through scoring and persistence."""

    model_config = ConfigDict(extra="forbid")

    outcome: Literal["persisted", "duplicate", "rejected"]
    lead_id: str | None = None
    lead: PersistedLeadSnapshot | None = None
    extraction_status: Literal["success", "failed"]
    completeness: LeadDataCompletenessResult | None = None
    qualification: LeadQualificationResult | None = None
    reason: str | None = None
    errors: list[str] = Field(default_factory=list)


def _has_accepted_fields(extraction: LeadExtractionResult) -> bool:
    return any(
        getattr(extraction.fields, name) is not None for name in LEAD_FIELD_NAMES
    )


def _normalize_source(source: str | None) -> str | None:
    if source is None:
        return None
    normalized = normalize_whitespace(source)
    if not normalized:
        return None
    if len(normalized) > SOURCE_MAX_LENGTH:
        raise ValueError(f"source must be at most {SOURCE_MAX_LENGTH} characters.")
    return normalized


def _normalize_key(idempotency_key: str | None) -> str | None:
    if idempotency_key is None:
        return None
    cleaned = idempotency_key.strip()
    if not cleaned:
        raise ValueError("idempotency_key must not be blank.")
    return cleaned


def process_extraction_and_persist_lead(
    session: Session,
    *,
    actor: ActorContext,
    extraction: LeadExtractionResult,
    source: str | None = None,
    idempotency_key: str | None = None,
    workspace_id: str | None = None,
    authorizer: SalesAuthorizer = DEFAULT_SALES_AUTHORIZER,
) -> LeadWorkflowResult:
    """Score a validated extraction and persist accepted lead data safely.

    Failed extractions or extractions with zero usable fields are rejected
    without creating a database record. Duplicate ``idempotency_key`` values
    inside the same workspace return the existing lead record with
    ``outcome='duplicate'``. ``LeadStatus`` is always initialized to ``new``.
    """
    ws = authorizer.authorize_workspace_write(
        actor,
        workspace_id,
        action="persist_lead",
    )
    normalized_source = _normalize_source(source)
    normalized_key = _normalize_key(idempotency_key)

    if extraction.status != "success":
        return LeadWorkflowResult(
            outcome="rejected",
            lead_id=None,
            lead=None,
            extraction_status="failed",
            completeness=None,
            qualification=None,
            reason="extraction_failed",
            errors=list(extraction.errors),
        )

    if not _has_accepted_fields(extraction):
        return LeadWorkflowResult(
            outcome="rejected",
            lead_id=None,
            lead=None,
            extraction_status="success",
            completeness=score_lead_data_completeness(
                extraction.fields,
                source=normalized_source,
            ),
            qualification=score_lead_qualification(extraction),
            reason="no_usable_lead_fields",
            errors=list(extraction.errors),
        )

    if normalized_key is not None:
        try:
            existing = get_lead_by_idempotency_key(
                session,
                workspace_id=ws,
                idempotency_key=normalized_key,
            )
        except SQLAlchemyError as exc:
            raise SalesPersistenceError(
                "Failed to check existing lead record due to a database error."
            ) from exc
        if existing is not None:
            return LeadWorkflowResult(
                outcome="duplicate",
                lead_id=existing.id,
                lead=PersistedLeadSnapshot.from_orm_lead(existing),
                extraction_status="success",
                completeness=None,
                qualification=None,
                reason="idempotency_key_exists",
                errors=[],
            )

    completeness = score_lead_data_completeness(
        extraction.fields,
        source=normalized_source,
    )
    qualification = score_lead_qualification(extraction)
    scoring_payload = build_persisted_scoring_payload(completeness, qualification)

    try:
        with session.begin_nested():
            lead = create_lead(
                session,
                workspace_id=ws,
                contact_name=extraction.fields.contact_name,
                contact_email=extraction.fields.contact_email,
                contact_phone=extraction.fields.contact_phone,
                company=extraction.fields.company,
                interest=extraction.fields.interest,
                budget=extraction.fields.budget,
                timeline=extraction.fields.timeline,
                lead_score=qualification.qualification_score,
                scoring_breakdown=scoring_payload,
                status=LeadStatus.NEW.value,
                source=normalized_source,
                idempotency_key=normalized_key,
            )
    except IntegrityError as exc:
        if normalized_key is not None:
            existing = get_lead_by_idempotency_key(
                session,
                workspace_id=ws,
                idempotency_key=normalized_key,
            )
            if existing is not None:
                return LeadWorkflowResult(
                    outcome="duplicate",
                    lead_id=existing.id,
                    lead=PersistedLeadSnapshot.from_orm_lead(existing),
                    extraction_status="success",
                    completeness=completeness,
                    qualification=qualification,
                    reason="idempotency_key_conflict",
                    errors=[],
                )
        raise SalesPersistenceError(
            "Lead could not be persisted due to a database constraint violation."
        ) from exc
    except SQLAlchemyError as exc:
        raise SalesPersistenceError(
            "Lead could not be persisted due to a database error."
        ) from exc

    return LeadWorkflowResult(
        outcome="persisted",
        lead_id=lead.id,
        lead=PersistedLeadSnapshot.from_orm_lead(lead),
        extraction_status="success",
        completeness=completeness,
        qualification=qualification,
        reason=None,
        errors=[],
    )


async def run_sales_lead_workflow(
    session: Session,
    *,
    actor: ActorContext,
    request: AgentRequest,
    source: str | None = None,
    idempotency_key: str | None = None,
    authorizer: SalesAuthorizer = DEFAULT_SALES_AUTHORIZER,
    extract_fn: ExtractFn | None = None,
) -> LeadWorkflowResult:
    """Run extraction on ``request`` and persist the accepted lead safely."""
    ws = authorizer.authorize_workspace_write(
        actor,
        request.workspace_id,
        action="run_sales_lead_workflow",
    )
    extractor = extract_lead if extract_fn is None else extract_fn
    extraction = await extractor(request.query)
    return process_extraction_and_persist_lead(
        session,
        actor=actor,
        extraction=extraction,
        source=source,
        idempotency_key=idempotency_key,
        workspace_id=ws,
        authorizer=authorizer,
    )


def get_persisted_lead(
    session: Session,
    *,
    actor: ActorContext,
    lead_id: str,
    workspace_id: str | None = None,
    authorizer: SalesAuthorizer = DEFAULT_SALES_AUTHORIZER,
) -> PersistedLeadSnapshot | None:
    """Fetch a lead strictly within the actor's authorized workspace."""
    ws = authorizer.authorize_workspace_read(
        actor,
        workspace_id,
        action="get_lead",
    )
    try:
        lead = get_lead(session, workspace_id=ws, lead_id=lead_id)
    except SQLAlchemyError as exc:
        raise SalesPersistenceError(
            "Failed to read lead record due to a database error."
        ) from exc
    if lead is None:
        return None
    return PersistedLeadSnapshot.from_orm_lead(lead)


def list_persisted_leads(
    session: Session,
    *,
    actor: ActorContext,
    status: str | LeadStatus | None = None,
    limit: int = 100,
    offset: int = 0,
    workspace_id: str | None = None,
    authorizer: SalesAuthorizer = DEFAULT_SALES_AUTHORIZER,
) -> list[PersistedLeadSnapshot]:
    """List leads strictly within the actor's authorized workspace."""
    ws = authorizer.authorize_workspace_read(
        actor,
        workspace_id,
        action="list_leads",
    )
    try:
        leads = list_leads(
            session,
            workspace_id=ws,
            status=status,
            limit=limit,
            offset=offset,
        )
    except SQLAlchemyError as exc:
        raise SalesPersistenceError(
            "Failed to list lead records due to a database error."
        ) from exc
    return [PersistedLeadSnapshot.from_orm_lead(lead) for lead in leads]


def _normalize_optional_field(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        cleaned = normalize_whitespace(value)
        return cleaned or None
    return value


def update_persisted_lead(
    session: Session,
    *,
    actor: ActorContext,
    lead_id: str,
    expected_version: int | None = None,
    changes: Mapping[str, Any] | None = None,
    workspace_id: str | None = None,
    authorizer: SalesAuthorizer = DEFAULT_SALES_AUTHORIZER,
    **fields: Any,
) -> PersistedLeadSnapshot | None:
    """Update a lead strictly within the actor's authorized workspace.

    Uses optimistic locking on ``Lead.version`` so concurrent PATCH requests
    cannot overwrite fresher fields, scores, or provenance with stale data.
    When ``expected_version`` is omitted, the freshly loaded version is used
    for the atomic UPDATE check. Transaction ownership stays with the caller.
    """
    ws = authorizer.authorize_workspace_write(
        actor,
        workspace_id,
        action="update_lead",
    )
    if expected_version is not None:
        if isinstance(expected_version, bool) or not isinstance(expected_version, int):
            raise ValueError("expected_version must be an integer")
        if expected_version < 1:
            raise ValueError("expected_version must be at least 1")

    merged: dict[str, Any] = dict(changes) if changes is not None else {}
    duplicate = set(merged) & set(fields)
    if duplicate:
        raise ValueError(f"duplicate update fields: {sorted(duplicate)}")
    merged.update(fields)

    try:
        existing = get_lead(session, workspace_id=ws, lead_id=lead_id)
    except SQLAlchemyError as exc:
        raise SalesPersistenceError(
            "Failed to read lead record due to a database error."
        ) from exc
    if existing is None:
        return None

    target_version = (
        expected_version if expected_version is not None else existing.version
    )
    if existing.version != target_version:
        raise LeadVersionConflictError(
            "Lead was modified by another request. Reload the latest version and retry."
        )

    rescore_trigger_keys = set(LEAD_FIELD_NAMES) | {"source"}
    if not (set(merged) & rescore_trigger_keys):
        try:
            with session.begin_nested():
                updated = update_lead(
                    session,
                    workspace_id=ws,
                    lead_id=lead_id,
                    expected_version=target_version,
                    changes=merged,
                )
        except (ValueError, LeadVersionConflictError):
            raise
        except SQLAlchemyError as exc:
            raise SalesPersistenceError(
                "Failed to update lead record due to a database error."
            ) from exc
        if updated is None:
            return None
        return PersistedLeadSnapshot.from_orm_lead(updated)

    updated_values: dict[str, str | None] = {}
    edited_field_names: set[str] = set()
    normalized_merged = dict(merged)

    for name in LEAD_FIELD_NAMES:
        current_val = _normalize_optional_field(getattr(existing, name))
        if name in normalized_merged:
            proposed_val = _normalize_optional_field(normalized_merged[name])
            normalized_merged[name] = proposed_val
            if proposed_val != current_val:
                edited_field_names.add(name)
            updated_values[name] = proposed_val
        else:
            updated_values[name] = current_val

    updated_source = (
        _normalize_optional_field(normalized_merged["source"])
        if "source" in normalized_merged
        else existing.source
    )
    source_changed = "source" in normalized_merged and updated_source != existing.source
    if "source" in normalized_merged:
        normalized_merged["source"] = _normalize_source(updated_source)

    if edited_field_names or source_changed:
        updated_lead_fields = LeadFields.model_validate(updated_values)
        _completeness, qualification, scoring_payload = (
            recalculate_lead_scoring_with_provenance(
                existing_scoring_breakdown=existing.scoring_breakdown,
                updated_fields=updated_lead_fields,
                source=updated_source,
                edited_field_names=edited_field_names,
                actor_id=actor.actor_id,
                verified_at=datetime.now(timezone.utc),
            )
        )
        normalized_merged["lead_score"] = qualification.qualification_score
        normalized_merged["scoring_breakdown"] = scoring_payload

    try:
        with session.begin_nested():
            updated = update_lead(
                session,
                workspace_id=ws,
                lead_id=lead_id,
                expected_version=target_version,
                changes=normalized_merged,
            )
    except (ValueError, LeadVersionConflictError):
        raise
    except SQLAlchemyError as exc:
        raise SalesPersistenceError(
            "Failed to update lead record due to a database error."
        ) from exc
    if updated is None:
        return None
    return PersistedLeadSnapshot.from_orm_lead(updated)


class SalesWorkflowService:
    """Injectable facade exposing Sales lead workflow methods."""

    def __init__(
        self,
        *,
        authorizer: SalesAuthorizer = DEFAULT_SALES_AUTHORIZER,
    ) -> None:
        self._authorizer = authorizer

    def process_extraction(
        self,
        session: Session,
        *,
        actor: ActorContext,
        extraction: LeadExtractionResult,
        source: str | None = None,
        idempotency_key: str | None = None,
        workspace_id: str | None = None,
    ) -> LeadWorkflowResult:
        return process_extraction_and_persist_lead(
            session,
            actor=actor,
            extraction=extraction,
            source=source,
            idempotency_key=idempotency_key,
            workspace_id=workspace_id,
            authorizer=self._authorizer,
        )

    async def run_lead_workflow(
        self,
        session: Session,
        *,
        actor: ActorContext,
        request: AgentRequest,
        source: str | None = None,
        idempotency_key: str | None = None,
        extract_fn: ExtractFn | None = None,
    ) -> LeadWorkflowResult:
        return await run_sales_lead_workflow(
            session,
            actor=actor,
            request=request,
            source=source,
            idempotency_key=idempotency_key,
            authorizer=self._authorizer,
            extract_fn=extract_fn,
        )

    def get_lead(
        self,
        session: Session,
        *,
        actor: ActorContext,
        lead_id: str,
        workspace_id: str | None = None,
    ) -> PersistedLeadSnapshot | None:
        return get_persisted_lead(
            session,
            actor=actor,
            lead_id=lead_id,
            workspace_id=workspace_id,
            authorizer=self._authorizer,
        )

    def list_leads(
        self,
        session: Session,
        *,
        actor: ActorContext,
        status: str | LeadStatus | None = None,
        limit: int = 100,
        offset: int = 0,
        workspace_id: str | None = None,
    ) -> list[PersistedLeadSnapshot]:
        return list_persisted_leads(
            session,
            actor=actor,
            status=status,
            limit=limit,
            offset=offset,
            workspace_id=workspace_id,
            authorizer=self._authorizer,
        )

    def update_lead(
        self,
        session: Session,
        *,
        actor: ActorContext,
        lead_id: str,
        expected_version: int | None = None,
        changes: Mapping[str, Any] | None = None,
        workspace_id: str | None = None,
        **fields: Any,
    ) -> PersistedLeadSnapshot | None:
        return update_persisted_lead(
            session,
            actor=actor,
            lead_id=lead_id,
            expected_version=expected_version,
            changes=changes,
            workspace_id=workspace_id,
            authorizer=self._authorizer,
            **fields,
        )
