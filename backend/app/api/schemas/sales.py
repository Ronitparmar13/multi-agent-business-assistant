"""Pydantic HTTP request and response schemas for the versioned Sales API.

Security invariants:
- Request models forbid extra keys (``extra="forbid"``) so clients cannot inject
  ``workspace_id``, ``trusted``, ``roles``, ``user_id``, or score overrides.
- ORM instances are never returned directly from FastAPI routes.
- Completeness and qualification scores are always exposed as separate fields.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.agents.sales_agent.email_drafts import FollowUpDraftSnapshot
from app.agents.sales_agent.qualification import QUALIFICATION_DISCLAIMER
from app.agents.sales_agent.workflow import PersistedLeadSnapshot
from app.database.models import FollowUpDraftStatus, LeadStatus


class PrincipalInfoResponse(BaseModel):
    """Verified caller identity and UI capability flags derived from JWT."""

    model_config = ConfigDict(extra="forbid")

    actor_id: str
    workspace_id: str
    roles: list[str]
    can_edit_leads: bool
    can_generate_drafts: bool
    can_approve_and_send: bool


class CreateLeadRequest(BaseModel):
    """Conversation payload submitted to extract, score, and persist a lead."""

    model_config = ConfigDict(extra="forbid")

    query: str = Field(..., min_length=1, max_length=8_000)
    conversation_id: str | None = Field(default=None, min_length=1, max_length=128)
    message_id: str | None = Field(default=None, min_length=1, max_length=128)
    source: str | None = Field(default=None, max_length=64)
    idempotency_key: str | None = Field(default=None, min_length=1, max_length=128)


class UpdateLeadRequest(BaseModel):
    """Editable fields permitted on an existing workspace-scoped lead."""

    model_config = ConfigDict(extra="forbid")

    expected_version: int | None = Field(default=None, ge=1)
    contact_name: str | None = Field(default=None, max_length=255)
    contact_email: str | None = Field(default=None, max_length=255)
    contact_phone: str | None = Field(default=None, max_length=64)
    company: str | None = Field(default=None, max_length=255)
    interest: str | None = Field(default=None, max_length=2_000)
    budget: str | None = Field(default=None, max_length=128)
    timeline: str | None = Field(default=None, max_length=128)
    status: LeadStatus | None = None
    source: str | None = Field(default=None, max_length=64)


class LeadResponse(BaseModel):
    """Serialized lead with completeness and qualification scores kept separate."""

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
    status: str
    source: str | None = None
    callback_topic: str | None = None
    idempotency_key: str | None = None
    version: int = 1
    completeness_score: float | None = None
    completeness_rubric_version: str | None = None
    completeness_breakdown: dict[str, Any] | None = None
    qualification_score: float | None = None
    qualification_rubric_version: str | None = None
    qualification_breakdown: dict[str, Any] | None = None
    qualification_notes: list[str] = Field(default_factory=list)
    scoring_disclaimer: str = QUALIFICATION_DISCLAIMER
    created_at: datetime | None = None
    updated_at: datetime | None = None

    @classmethod
    def from_snapshot(cls, lead: PersistedLeadSnapshot) -> LeadResponse:
        raw_payload = lead.scoring_breakdown or {}
        completeness_obj = raw_payload.get("completeness")
        qualification_obj = raw_payload.get("qualification")

        completeness_score = None
        completeness_version = None
        completeness_breakdown = None
        if isinstance(completeness_obj, dict):
            completeness_score = completeness_obj.get("lead_data_completeness_score")
            completeness_version = completeness_obj.get("rubric_version")
            completeness_breakdown = completeness_obj

        qualification_score = None
        qualification_version = None
        qualification_breakdown = None
        qualification_notes: list[str] = []
        if isinstance(qualification_obj, dict):
            qualification_score = qualification_obj.get("qualification_score")
            qualification_version = qualification_obj.get("rubric_version")
            qualification_breakdown = qualification_obj
            raw_notes = qualification_obj.get("notes")
            if isinstance(raw_notes, list):
                qualification_notes = [str(item) for item in raw_notes]
        elif lead.lead_score is not None:
            qualification_score = lead.lead_score

        raw_topic = raw_payload.get("chat_topic")
        callback_topic: str | None = None
        if isinstance(raw_topic, str) and raw_topic.strip():
            callback_topic = raw_topic.strip()
        elif lead.interest and lead.interest.strip():
            callback_topic = lead.interest.strip()
        elif lead.budget and lead.budget.strip():
            callback_topic = f"Budget {lead.budget.strip()}"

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
            status=lead.status,
            source=lead.source,
            callback_topic=callback_topic,
            idempotency_key=lead.idempotency_key,
            version=lead.version,
            completeness_score=completeness_score,
            completeness_rubric_version=completeness_version,
            completeness_breakdown=completeness_breakdown,
            qualification_score=qualification_score,
            qualification_rubric_version=qualification_version,
            qualification_breakdown=qualification_breakdown,
            qualification_notes=qualification_notes,
            scoring_disclaimer=str(
                raw_payload.get("disclaimer") or QUALIFICATION_DISCLAIMER
            ),
            created_at=lead.created_at,
            updated_at=lead.updated_at,
        )


class LeadProcessResponse(BaseModel):
    """Response for ``POST /api/v1/sales/leads``."""

    model_config = ConfigDict(extra="forbid")

    outcome: Literal["persisted", "duplicate", "rejected"]
    lead: LeadResponse | None = None
    extraction_status: Literal["success", "failed"]
    reason: str | None = None
    errors: list[str] = Field(default_factory=list)


class LeadListResponse(BaseModel):
    """Paginated list of workspace-scoped leads."""

    model_config = ConfigDict(extra="forbid")

    items: list[LeadResponse]
    total: int
    limit: int
    offset: int


class GenerateFollowUpDraftRequest(BaseModel):
    """Optional parameters for generating a grounded follow-up email draft."""

    model_config = ConfigDict(extra="forbid")

    conversation_context: str | None = Field(default=None, max_length=2_000)
    recipient_email: str | None = Field(default=None, max_length=255)
    idempotency_key: str | None = Field(default=None, min_length=1, max_length=128)


class EditFollowUpDraftRequest(BaseModel):
    """Editable follow-up draft fields prior to approval."""

    model_config = ConfigDict(extra="forbid")

    subject: str | None = Field(default=None, min_length=1, max_length=255)
    body: str | None = Field(default=None, min_length=1, max_length=8_000)
    recipient_email: str | None = Field(default=None, max_length=255)
    clear_recipient_email: bool = False


class DraftReasonRequest(BaseModel):
    """Optional sanitized reason for rejecting or cancelling a draft."""

    model_config = ConfigDict(extra="forbid")

    reason: str | None = Field(default=None, max_length=300)


class SendFollowUpDraftRequest(BaseModel):
    """Optional send idempotency key for delivering an approved draft."""

    model_config = ConfigDict(extra="forbid")

    idempotency_key: str | None = Field(default=None, min_length=1, max_length=128)


class FollowUpDraftResponse(BaseModel):
    """Serialized follow-up draft record."""

    model_config = ConfigDict(extra="forbid")

    id: str
    workspace_id: str
    lead_id: str
    recipient_email: str | None = None
    subject: str
    body: str
    status: str
    approved_by: str | None = None
    approved_at: datetime | None = None
    sent_at: datetime | None = None
    provider_message_id: str | None = None
    sanitized_error: str | None = None
    idempotency_key: str | None = None
    send_idempotency_key: str | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None

    @classmethod
    def from_snapshot(cls, draft: FollowUpDraftSnapshot) -> FollowUpDraftResponse:
        return cls(**draft.model_dump())


class FollowUpDraftActionResponse(BaseModel):
    """Outcome wrapper for draft creation and lifecycle transitions."""

    model_config = ConfigDict(extra="forbid")

    outcome: str
    draft: FollowUpDraftResponse
    model_used: str | None = None


class FollowUpDraftListResponse(BaseModel):
    """Paginated list of workspace-scoped follow-up drafts."""

    model_config = ConfigDict(extra="forbid")

    items: list[FollowUpDraftResponse]
    total: int
    limit: int
    offset: int


class FollowUpSendResponse(BaseModel):
    """Outcome of sending an explicitly approved follow-up email."""

    model_config = ConfigDict(extra="forbid")

    outcome: Literal["sent", "failed", "already_sent"]
    draft: FollowUpDraftResponse
    provider_called: bool
    provider_message_id: str | None = None
    sanitized_error: str | None = None


class DeliveryStatusResponse(BaseModel):
    """Dedicated delivery status projection for a follow-up draft."""

    model_config = ConfigDict(extra="forbid")

    draft_id: str
    lead_id: str
    status: str
    recipient_email: str | None = None
    approved_by: str | None = None
    approved_at: datetime | None = None
    sent_at: datetime | None = None
    provider_message_id: str | None = None
    sanitized_error: str | None = None
    can_send: bool

    @classmethod
    def from_snapshot(cls, draft: FollowUpDraftSnapshot) -> DeliveryStatusResponse:
        return cls(
            draft_id=draft.id,
            lead_id=draft.lead_id,
            status=draft.status,
            recipient_email=draft.recipient_email,
            approved_by=draft.approved_by,
            approved_at=draft.approved_at,
            sent_at=draft.sent_at,
            provider_message_id=draft.provider_message_id,
            sanitized_error=draft.sanitized_error,
            can_send=(
                draft.status == FollowUpDraftStatus.APPROVED.value
                and bool(draft.approved_by)
                and draft.approved_at is not None
                and bool(draft.recipient_email)
            ),
        )


class ErrorResponse(BaseModel):
    """Sanitized API error envelope."""

    model_config = ConfigDict(extra="forbid")

    detail: str
    request_id: str | None = None
