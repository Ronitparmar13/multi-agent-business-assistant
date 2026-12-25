"""Versioned FastAPI routes for the Sales Agent workflow (``/api/v1/sales``)."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.agents.sales_agent.auth import (
    DRAFT_GENERATION_ALLOWED_ROLES,
    HUMAN_APPROVAL_ALLOWED_ROLES,
    ActorContext,
    SalesAuthorizationError,
)
from app.agents.sales_agent.email_drafts import (
    DraftGenerationError,
    DraftLeadNotFoundError,
    DraftLifecycleError,
    DraftLLMFn,
    DraftNotFoundError,
    DraftValidationError,
    FollowUpDraftSnapshot,
    approve_follow_up_draft,
    cancel_follow_up_draft,
    edit_follow_up_draft,
    generate_follow_up_draft,
    reject_follow_up_draft,
    send_approved_follow_up,
    submit_follow_up_for_approval,
)
from app.agents.sales_agent.email_provider import (
    EmailConfigurationError,
    EmailProvider,
    sanitize_email_error,
)
from app.agents.sales_agent.workflow import (
    ExtractFn,
    LeadVersionConflictError,
    PersistedLeadSnapshot,
    SalesPersistenceError,
    get_persisted_lead,
    run_sales_lead_workflow,
    update_persisted_lead,
)
from app.api.dependencies import (
    get_current_actor,
    get_draft_llm_fn,
    get_email_provider,
    get_extract_fn,
    get_request_id,
    make_rate_limit_checker,
)
from app.api.schemas.sales import (
    CreateLeadRequest,
    DeliveryStatusResponse,
    DraftReasonRequest,
    EditFollowUpDraftRequest,
    FollowUpDraftActionResponse,
    FollowUpDraftListResponse,
    FollowUpDraftResponse,
    FollowUpSendResponse,
    GenerateFollowUpDraftRequest,
    LeadListResponse,
    LeadProcessResponse,
    LeadResponse,
    PrincipalInfoResponse,
    SendFollowUpDraftRequest,
    UpdateLeadRequest,
)
from app.core.security import record_audit_event
from app.database.follow_up_draft_repository import (
    count_follow_up_drafts,
    get_follow_up_draft,
    list_follow_up_drafts,
)
from app.database.lead_repository import count_leads, get_lead, list_leads
from app.database.models import FollowUpDraftStatus, LeadStatus
from app.database.session import get_db
from app.schemas.agent import AgentRequest

router = APIRouter(prefix="/api/v1/sales", tags=["sales"])

_limit_lead_create = make_rate_limit_checker(
    action="sales_lead_create",
    limit_attr="rate_limit_lead_create_per_window",
)
_limit_draft_generate = make_rate_limit_checker(
    action="sales_draft_generate",
    limit_attr="rate_limit_draft_generate_per_window",
)
_limit_email_send = make_rate_limit_checker(
    action="sales_email_send",
    limit_attr="rate_limit_email_send_per_window",
)


def _commit_or_503(db: Session) -> None:
    try:
        db.commit()
    except SQLAlchemyError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database error while saving changes.",
        ) from None


def _raise_for_domain_error(exc: Exception) -> None:
    if isinstance(exc, SalesAuthorizationError):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have permission to perform this action.",
        ) from None
    if isinstance(exc, (DraftNotFoundError, DraftLeadNotFoundError)):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Requested resource not found.",
        ) from None
    if isinstance(exc, (DraftLifecycleError, LeadVersionConflictError)):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from None
    if isinstance(exc, DraftValidationError):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from None
    if isinstance(exc, EmailConfigurationError):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from None
    if isinstance(exc, DraftGenerationError):
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=sanitize_email_error(exc),
        ) from None
    if isinstance(exc, SalesPersistenceError):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database operation failed.",
        ) from None
    if isinstance(exc, ValueError):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from None
    raise exc


@router.get("/me", response_model=PrincipalInfoResponse)
def get_me(actor: ActorContext = Depends(get_current_actor)) -> PrincipalInfoResponse:
    roles = sorted(actor.roles)
    role_set = set(roles)
    return PrincipalInfoResponse(
        actor_id=actor.actor_id,
        workspace_id=actor.workspace_id,
        roles=roles,
        can_edit_leads=bool(role_set & HUMAN_APPROVAL_ALLOWED_ROLES),
        can_generate_drafts=bool(role_set & DRAFT_GENERATION_ALLOWED_ROLES),
        can_approve_and_send=bool(role_set & HUMAN_APPROVAL_ALLOWED_ROLES),
    )


@router.post(
    "/leads",
    response_model=LeadProcessResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_lead_endpoint(
    payload: CreateLeadRequest,
    response: Response,
    actor: ActorContext = Depends(get_current_actor),
    _rate: None = Depends(_limit_lead_create),
    db: Session = Depends(get_db),
    extract_fn: ExtractFn | None = Depends(get_extract_fn),
    request_id: str | None = Depends(get_request_id),
) -> Any:
    agent_request = AgentRequest(
        query=payload.query,
        user_id=actor.actor_id,
        workspace_id=actor.workspace_id,
        conversation_id=payload.conversation_id or f"conv-{uuid.uuid4()}",
        message_id=payload.message_id or f"msg-{uuid.uuid4()}",
    )
    try:
        result = await run_sales_lead_workflow(
            db,
            actor=actor,
            request=agent_request,
            source=payload.source,
            idempotency_key=payload.idempotency_key,
            extract_fn=extract_fn,
        )
    except Exception as exc:
        db.rollback()
        record_audit_event(
            db,
            actor=actor,
            action="sales.lead.create",
            resource_type="lead",
            outcome="denied" if isinstance(exc, SalesAuthorizationError) else "failed",
            request_id=request_id,
            details={"error_type": type(exc).__name__},
        )
        try:
            db.commit()
        except SQLAlchemyError:
            db.rollback()
        _raise_for_domain_error(exc)

    lead_response = (
        LeadResponse.from_snapshot(result.lead) if result.lead is not None else None
    )
    audit_details: dict[str, Any] = {
        "extraction_status": result.extraction_status,
        "reason": result.reason,
    }
    if result.qualification is not None:
        audit_details["qualification_score"] = result.qualification.qualification_score
    if result.completeness is not None:
        audit_details["completeness_score"] = (
            result.completeness.lead_data_completeness_score
        )

    record_audit_event(
        db,
        actor=actor,
        action="sales.lead.create",
        resource_type="lead",
        resource_id=result.lead_id,
        outcome=result.outcome,
        request_id=request_id,
        details=audit_details,
    )
    _commit_or_503(db)

    body = LeadProcessResponse(
        outcome=result.outcome,
        lead=lead_response,
        extraction_status=result.extraction_status,
        reason=result.reason,
        errors=list(result.errors),
    )
    if result.outcome == "rejected":
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            content=body.model_dump(mode="json"),
        )
    if result.outcome == "duplicate":
        response.status_code = status.HTTP_200_OK
    return body


@router.get("/leads", response_model=LeadListResponse)
def list_leads_endpoint(
    status_filter: LeadStatus | None = Query(default=None, alias="status"),
    search: str | None = Query(default=None, max_length=120),
    limit: int = Query(default=25, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    actor: ActorContext = Depends(get_current_actor),
    db: Session = Depends(get_db),
) -> LeadListResponse:
    try:
        status_value = status_filter.value if status_filter is not None else None
        rows = list_leads(
            db,
            workspace_id=actor.workspace_id,
            status=status_value,
            search=search,
            limit=limit,
            offset=offset,
        )
        total = count_leads(
            db,
            workspace_id=actor.workspace_id,
            status=status_value,
            search=search,
        )
    except SQLAlchemyError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database error while listing leads.",
        ) from None

    items = [
        LeadResponse.from_snapshot(PersistedLeadSnapshot.from_orm_lead(row))
        for row in rows
    ]
    return LeadListResponse(items=items, total=total, limit=limit, offset=offset)


@router.get("/leads/{lead_id}", response_model=LeadResponse)
def get_lead_endpoint(
    lead_id: str,
    actor: ActorContext = Depends(get_current_actor),
    db: Session = Depends(get_db),
) -> LeadResponse:
    try:
        lead = get_persisted_lead(db, actor=actor, lead_id=lead_id)
    except Exception as exc:
        _raise_for_domain_error(exc)
    if lead is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Lead not found.",
        )
    return LeadResponse.from_snapshot(lead)


@router.patch("/leads/{lead_id}", response_model=LeadResponse)
def update_lead_endpoint(
    lead_id: str,
    payload: UpdateLeadRequest,
    actor: ActorContext = Depends(get_current_actor),
    db: Session = Depends(get_db),
    request_id: str | None = Depends(get_request_id),
) -> LeadResponse:
    if not (actor.roles & HUMAN_APPROVAL_ALLOWED_ROLES):
        record_audit_event(
            db,
            actor=actor,
            action="sales.lead.update",
            resource_type="lead",
            resource_id=lead_id,
            outcome="denied",
            request_id=request_id,
        )
        try:
            db.commit()
        except SQLAlchemyError:
            db.rollback()
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have permission to update leads.",
        )

    changes = payload.model_dump(exclude_unset=True)
    expected_version = changes.pop("expected_version", None)
    if "status" in changes and changes["status"] is not None:
        changes["status"] = changes["status"].value

    try:
        updated = update_persisted_lead(
            db,
            actor=actor,
            lead_id=lead_id,
            expected_version=expected_version,
            changes=changes,
        )
    except Exception as exc:
        db.rollback()
        if isinstance(exc, LeadVersionConflictError):
            record_audit_event(
                db,
                actor=actor,
                action="sales.lead.update",
                resource_type="lead",
                resource_id=lead_id,
                outcome="conflict",
                request_id=request_id,
                details={"expected_version": expected_version},
            )
            try:
                db.commit()
            except SQLAlchemyError:
                db.rollback()
        _raise_for_domain_error(exc)

    if updated is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Lead not found.",
        )

    lead_response = LeadResponse.from_snapshot(updated)
    qual_breakdown = (
        lead_response.qualification_breakdown.get("breakdown", {})
        if isinstance(lead_response.qualification_breakdown, dict)
        else {}
    )
    manually_verified_fields = sorted(
        field_name
        for field_name in changes
        if isinstance(qual_breakdown.get(field_name), dict)
        and qual_breakdown[field_name].get("provenance") == "manually_verified"
    )
    record_audit_event(
        db,
        actor=actor,
        action="sales.lead.update",
        resource_type="lead",
        resource_id=updated.id,
        outcome="success",
        request_id=request_id,
        details={
            "updated_fields": sorted(changes.keys()),
            "manually_verified_fields": manually_verified_fields,
            "status": updated.status,
            "version": updated.version,
            "completeness_score": lead_response.completeness_score,
            "qualification_score": lead_response.qualification_score,
        },
    )
    _commit_or_503(db)
    return lead_response


@router.post(
    "/leads/{lead_id}/follow-up-drafts",
    response_model=FollowUpDraftActionResponse,
    status_code=status.HTTP_201_CREATED,
)
def generate_draft_endpoint(
    lead_id: str,
    payload: GenerateFollowUpDraftRequest,
    response: Response,
    actor: ActorContext = Depends(get_current_actor),
    _rate: None = Depends(_limit_draft_generate),
    db: Session = Depends(get_db),
    draft_llm_fn: DraftLLMFn | None = Depends(get_draft_llm_fn),
    request_id: str | None = Depends(get_request_id),
) -> FollowUpDraftActionResponse:
    try:
        result = generate_follow_up_draft(
            db,
            actor=actor,
            lead_id=lead_id,
            idempotency_key=payload.idempotency_key,
            conversation_context=payload.conversation_context,
            recipient_email=payload.recipient_email,
            llm_fn=draft_llm_fn,
        )
    except Exception as exc:
        db.rollback()
        record_audit_event(
            db,
            actor=actor,
            action="sales.draft.generate",
            resource_type="follow_up_draft",
            outcome="denied" if isinstance(exc, SalesAuthorizationError) else "failed",
            request_id=request_id,
            details={"lead_id": lead_id, "error_type": type(exc).__name__},
        )
        try:
            db.commit()
        except SQLAlchemyError:
            db.rollback()
        _raise_for_domain_error(exc)

    record_audit_event(
        db,
        actor=actor,
        action="sales.draft.generate",
        resource_type="follow_up_draft",
        resource_id=result.draft.id,
        outcome=result.outcome,
        request_id=request_id,
        details={"lead_id": lead_id, "status": result.draft.status},
    )
    _commit_or_503(db)
    if result.outcome == "duplicate":
        response.status_code = status.HTTP_200_OK
    return FollowUpDraftActionResponse(
        outcome=result.outcome,
        draft=FollowUpDraftResponse.from_snapshot(result.draft),
        model_used=result.model_used,
    )


@router.get(
    "/leads/{lead_id}/follow-up-drafts",
    response_model=FollowUpDraftListResponse,
)
def list_lead_drafts_endpoint(
    lead_id: str,
    status_filter: FollowUpDraftStatus | None = Query(default=None, alias="status"),
    limit: int = Query(default=25, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    actor: ActorContext = Depends(get_current_actor),
    db: Session = Depends(get_db),
) -> FollowUpDraftListResponse:
    try:
        lead = get_lead(db, workspace_id=actor.workspace_id, lead_id=lead_id)
        if lead is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Lead not found.",
            )
        status_value = status_filter.value if status_filter is not None else None
        rows = list_follow_up_drafts(
            db,
            workspace_id=actor.workspace_id,
            lead_id=lead_id,
            status=status_value,
            limit=limit,
            offset=offset,
        )
        total = count_follow_up_drafts(
            db,
            workspace_id=actor.workspace_id,
            lead_id=lead_id,
            status=status_value,
        )
    except HTTPException:
        raise
    except SQLAlchemyError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database error while listing follow-up drafts.",
        ) from None

    items = [
        FollowUpDraftResponse.from_snapshot(FollowUpDraftSnapshot.from_orm_draft(row))
        for row in rows
    ]
    return FollowUpDraftListResponse(items=items, total=total, limit=limit, offset=offset)


@router.get("/follow-up-drafts", response_model=FollowUpDraftListResponse)
def list_workspace_drafts_endpoint(
    lead_id: str | None = Query(default=None),
    status_filter: FollowUpDraftStatus | None = Query(default=None, alias="status"),
    limit: int = Query(default=25, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    actor: ActorContext = Depends(get_current_actor),
    db: Session = Depends(get_db),
) -> FollowUpDraftListResponse:
    try:
        status_value = status_filter.value if status_filter is not None else None
        rows = list_follow_up_drafts(
            db,
            workspace_id=actor.workspace_id,
            lead_id=lead_id,
            status=status_value,
            limit=limit,
            offset=offset,
        )
        total = count_follow_up_drafts(
            db,
            workspace_id=actor.workspace_id,
            lead_id=lead_id,
            status=status_value,
        )
    except SQLAlchemyError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database error while listing follow-up drafts.",
        ) from None
    items = [
        FollowUpDraftResponse.from_snapshot(FollowUpDraftSnapshot.from_orm_draft(row))
        for row in rows
    ]
    return FollowUpDraftListResponse(items=items, total=total, limit=limit, offset=offset)


@router.get("/follow-up-drafts/{draft_id}", response_model=FollowUpDraftResponse)
def get_draft_endpoint(
    draft_id: str,
    actor: ActorContext = Depends(get_current_actor),
    db: Session = Depends(get_db),
) -> FollowUpDraftResponse:
    try:
        row = get_follow_up_draft(
            db,
            workspace_id=actor.workspace_id,
            draft_id=draft_id,
        )
    except SQLAlchemyError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database error while reading follow-up draft.",
        ) from None
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Follow-up draft not found.",
        )
    return FollowUpDraftResponse.from_snapshot(FollowUpDraftSnapshot.from_orm_draft(row))


@router.get(
    "/follow-up-drafts/{draft_id}/delivery-status",
    response_model=DeliveryStatusResponse,
)
def get_draft_delivery_status_endpoint(
    draft_id: str,
    actor: ActorContext = Depends(get_current_actor),
    db: Session = Depends(get_db),
) -> DeliveryStatusResponse:
    try:
        row = get_follow_up_draft(
            db,
            workspace_id=actor.workspace_id,
            draft_id=draft_id,
        )
    except SQLAlchemyError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database error while reading delivery status.",
        ) from None
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Follow-up draft not found.",
        )
    return DeliveryStatusResponse.from_snapshot(FollowUpDraftSnapshot.from_orm_draft(row))


@router.patch(
    "/follow-up-drafts/{draft_id}",
    response_model=FollowUpDraftActionResponse,
)
def edit_draft_endpoint(
    draft_id: str,
    payload: EditFollowUpDraftRequest,
    actor: ActorContext = Depends(get_current_actor),
    db: Session = Depends(get_db),
    request_id: str | None = Depends(get_request_id),
) -> FollowUpDraftActionResponse:
    try:
        result = edit_follow_up_draft(
            db,
            actor=actor,
            draft_id=draft_id,
            subject=payload.subject,
            body=payload.body,
            recipient_email=payload.recipient_email,
            clear_recipient_email=payload.clear_recipient_email,
        )
    except Exception as exc:
        db.rollback()
        _raise_for_domain_error(exc)

    updated_fields = sorted(payload.model_dump(exclude_unset=True).keys())
    record_audit_event(
        db,
        actor=actor,
        action="sales.draft.edit",
        resource_type="follow_up_draft",
        resource_id=result.draft.id,
        outcome="success",
        request_id=request_id,
        details={"updated_fields": updated_fields, "status": result.draft.status},
    )
    _commit_or_503(db)
    return FollowUpDraftActionResponse(
        outcome=result.outcome,
        draft=FollowUpDraftResponse.from_snapshot(result.draft),
    )


@router.post(
    "/follow-up-drafts/{draft_id}/submit",
    response_model=FollowUpDraftActionResponse,
)
def submit_draft_endpoint(
    draft_id: str,
    actor: ActorContext = Depends(get_current_actor),
    db: Session = Depends(get_db),
    request_id: str | None = Depends(get_request_id),
) -> FollowUpDraftActionResponse:
    try:
        result = submit_follow_up_for_approval(db, actor=actor, draft_id=draft_id)
    except Exception as exc:
        db.rollback()
        _raise_for_domain_error(exc)

    record_audit_event(
        db,
        actor=actor,
        action="sales.draft.submit",
        resource_type="follow_up_draft",
        resource_id=result.draft.id,
        outcome="success",
        request_id=request_id,
        details={"status": result.draft.status},
    )
    _commit_or_503(db)
    return FollowUpDraftActionResponse(
        outcome=result.outcome,
        draft=FollowUpDraftResponse.from_snapshot(result.draft),
    )


@router.post(
    "/follow-up-drafts/{draft_id}/approve",
    response_model=FollowUpDraftActionResponse,
)
def approve_draft_endpoint(
    draft_id: str,
    actor: ActorContext = Depends(get_current_actor),
    db: Session = Depends(get_db),
    request_id: str | None = Depends(get_request_id),
) -> FollowUpDraftActionResponse:
    try:
        result = approve_follow_up_draft(db, actor=actor, draft_id=draft_id)
    except Exception as exc:
        db.rollback()
        record_audit_event(
            db,
            actor=actor,
            action="sales.draft.approve",
            resource_type="follow_up_draft",
            resource_id=draft_id,
            outcome="denied" if isinstance(exc, SalesAuthorizationError) else "failed",
            request_id=request_id,
            details={"error_type": type(exc).__name__},
        )
        try:
            db.commit()
        except SQLAlchemyError:
            db.rollback()
        _raise_for_domain_error(exc)

    record_audit_event(
        db,
        actor=actor,
        action="sales.draft.approve",
        resource_type="follow_up_draft",
        resource_id=result.draft.id,
        outcome="success",
        request_id=request_id,
        details={"status": result.draft.status},
    )
    _commit_or_503(db)
    return FollowUpDraftActionResponse(
        outcome=result.outcome,
        draft=FollowUpDraftResponse.from_snapshot(result.draft),
    )


@router.post(
    "/follow-up-drafts/{draft_id}/reject",
    response_model=FollowUpDraftActionResponse,
)
def reject_draft_endpoint(
    draft_id: str,
    payload: DraftReasonRequest | None = None,
    actor: ActorContext = Depends(get_current_actor),
    db: Session = Depends(get_db),
    request_id: str | None = Depends(get_request_id),
) -> FollowUpDraftActionResponse:
    reason = payload.reason if payload is not None else None
    try:
        result = reject_follow_up_draft(
            db,
            actor=actor,
            draft_id=draft_id,
            reason=reason,
        )
    except Exception as exc:
        db.rollback()
        _raise_for_domain_error(exc)

    record_audit_event(
        db,
        actor=actor,
        action="sales.draft.reject",
        resource_type="follow_up_draft",
        resource_id=result.draft.id,
        outcome="success",
        request_id=request_id,
        details={"status": result.draft.status},
    )
    _commit_or_503(db)
    return FollowUpDraftActionResponse(
        outcome=result.outcome,
        draft=FollowUpDraftResponse.from_snapshot(result.draft),
    )


@router.post(
    "/follow-up-drafts/{draft_id}/cancel",
    response_model=FollowUpDraftActionResponse,
)
def cancel_draft_endpoint(
    draft_id: str,
    payload: DraftReasonRequest | None = None,
    actor: ActorContext = Depends(get_current_actor),
    db: Session = Depends(get_db),
    request_id: str | None = Depends(get_request_id),
) -> FollowUpDraftActionResponse:
    reason = payload.reason if payload is not None else None
    try:
        result = cancel_follow_up_draft(
            db,
            actor=actor,
            draft_id=draft_id,
            reason=reason,
        )
    except Exception as exc:
        db.rollback()
        _raise_for_domain_error(exc)

    record_audit_event(
        db,
        actor=actor,
        action="sales.draft.cancel",
        resource_type="follow_up_draft",
        resource_id=result.draft.id,
        outcome="success",
        request_id=request_id,
        details={"status": result.draft.status},
    )
    _commit_or_503(db)
    return FollowUpDraftActionResponse(
        outcome=result.outcome,
        draft=FollowUpDraftResponse.from_snapshot(result.draft),
    )


@router.post(
    "/follow-up-drafts/{draft_id}/send",
    response_model=FollowUpSendResponse,
)
def send_draft_endpoint(
    draft_id: str,
    payload: SendFollowUpDraftRequest | None = None,
    actor: ActorContext = Depends(get_current_actor),
    _rate: None = Depends(_limit_email_send),
    db: Session = Depends(get_db),
    provider: EmailProvider = Depends(get_email_provider),
    request_id: str | None = Depends(get_request_id),
) -> Any:
    idempotency_key = payload.idempotency_key if payload is not None else None
    try:
        result = send_approved_follow_up(
            db,
            actor=actor,
            draft_id=draft_id,
            provider=provider,
            idempotency_key=idempotency_key,
        )
    except EmailConfigurationError as exc:
        record_audit_event(
            db,
            actor=actor,
            action="sales.draft.send",
            resource_type="follow_up_draft",
            resource_id=draft_id,
            outcome="failed",
            request_id=request_id,
            details={"error_type": "EmailConfigurationError"},
        )
        try:
            db.commit()
        except SQLAlchemyError:
            db.rollback()
        _raise_for_domain_error(exc)
    except Exception as exc:
        db.rollback()
        record_audit_event(
            db,
            actor=actor,
            action="sales.draft.send",
            resource_type="follow_up_draft",
            resource_id=draft_id,
            outcome="denied" if isinstance(exc, SalesAuthorizationError) else "failed",
            request_id=request_id,
            details={"error_type": type(exc).__name__},
        )
        try:
            db.commit()
        except SQLAlchemyError:
            db.rollback()
        _raise_for_domain_error(exc)

    record_audit_event(
        db,
        actor=actor,
        action="sales.draft.send",
        resource_type="follow_up_draft",
        resource_id=result.draft.id,
        outcome=result.outcome,
        request_id=request_id,
        details={
            "status": result.draft.status,
            "provider_called": result.provider_called,
        },
    )
    _commit_or_503(db)

    body = FollowUpSendResponse(
        outcome=result.outcome,
        draft=FollowUpDraftResponse.from_snapshot(result.draft),
        provider_called=result.provider_called,
        provider_message_id=result.provider_message_id,
        sanitized_error=result.sanitized_error,
    )
    if result.outcome == "failed":
        return JSONResponse(
            status_code=status.HTTP_502_BAD_GATEWAY,
            content=body.model_dump(mode="json"),
        )
    return body
