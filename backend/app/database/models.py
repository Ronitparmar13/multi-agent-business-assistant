"""Shared ORM models. Sales must reuse ``Lead``; do not define another copy."""

from __future__ import annotations

import enum
import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.ext.mutable import MutableDict
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    """Declarative base for all application tables."""


class LeadStatus(str, enum.Enum):
    NEW = "new"
    QUALIFIED = "qualified"
    CONTACTED = "contacted"
    CONVERTED = "converted"
    LOST = "lost"
    DISQUALIFIED = "disqualified"


LEAD_STATUS_VALUES = tuple(status.value for status in LeadStatus)
LEAD_STATUS_CHECK_SQL = "status IN ({})".format(
    ", ".join(f"'{value}'" for value in LEAD_STATUS_VALUES)
)


class Lead(Base):
    """Workspace-scoped sales lead. Single canonical table ``leads``."""

    __tablename__ = "leads"
    __table_args__ = (
        CheckConstraint(LEAD_STATUS_CHECK_SQL, name="ck_leads_status_valid"),
        CheckConstraint("version >= 1", name="ck_leads_version_positive"),
        UniqueConstraint(
            "workspace_id",
            "idempotency_key",
            name="uq_leads_workspace_idempotency",
        ),
        Index("ix_leads_workspace_id", "workspace_id"),
        Index("ix_leads_workspace_email", "workspace_id", "contact_email"),
        Index("ix_leads_workspace_status", "workspace_id", "status"),
    )

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
    )
    workspace_id: Mapped[str] = mapped_column(String(64), nullable=False)

    contact_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    contact_email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    contact_phone: Mapped[str | None] = mapped_column(String(64), nullable=True)

    company: Mapped[str | None] = mapped_column(String(255), nullable=True)
    interest: Mapped[str | None] = mapped_column(Text, nullable=True)
    budget: Mapped[str | None] = mapped_column(String(128), nullable=True)
    timeline: Mapped[str | None] = mapped_column(String(128), nullable=True)

    lead_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    scoring_breakdown: Mapped[dict[str, Any] | None] = mapped_column(
        MutableDict.as_mutable(JSON),
        nullable=True,
    )

    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default=LeadStatus.NEW.value,
        server_default=LeadStatus.NEW.value,
    )
    source: Mapped[str | None] = mapped_column(String(64), nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    version: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=1,
        server_default="1",
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utcnow,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utcnow,
        onupdate=_utcnow,
        server_default=func.now(),
    )


class AuditLog(Base):
    """Append-only workspace-scoped security and workflow audit record."""

    __tablename__ = "audit_logs"
    __table_args__ = (
        Index("ix_audit_logs_workspace_created", "workspace_id", "created_at"),
        Index("ix_audit_logs_workspace_resource", "workspace_id", "resource_type", "resource_id"),
    )

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
    )
    workspace_id: Mapped[str] = mapped_column(String(64), nullable=False)
    actor_id: Mapped[str] = mapped_column(String(128), nullable=False)
    actor_roles: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    resource_type: Mapped[str] = mapped_column(String(64), nullable=False)
    resource_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    outcome: Mapped[str] = mapped_column(String(32), nullable=False)
    request_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    details: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utcnow,
        server_default=func.now(),
    )


class RateLimitBucket(Base):
    """Durable, multi-process fixed-window rate limit counter (SQLite & PostgreSQL)."""

    __tablename__ = "rate_limit_buckets"
    __table_args__ = (
        Index("ix_rate_limit_buckets_updated_at", "updated_at"),
    )

    bucket_key: Mapped[str] = mapped_column(String(255), primary_key=True)
    window_seconds: Mapped[int] = mapped_column(Integer, nullable=False)
    window_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    request_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utcnow,
        onupdate=_utcnow,
        server_default=func.now(),
    )


class FollowUpDraftStatus(str, enum.Enum):
    DRAFT = "draft"
    PENDING_APPROVAL = "pending_approval"
    APPROVED = "approved"
    SENT = "sent"
    REJECTED = "rejected"
    FAILED = "failed"
    CANCELLED = "cancelled"


FOLLOW_UP_DRAFT_STATUS_VALUES = tuple(status.value for status in FollowUpDraftStatus)
FOLLOW_UP_DRAFT_STATUS_CHECK_SQL = "status IN ({})".format(
    ", ".join(f"'{value}'" for value in FOLLOW_UP_DRAFT_STATUS_VALUES)
)
SENT_DELIVERY_PROOF_CHECK_SQL = (
    "status != 'sent' OR "
    "(provider_message_id IS NOT NULL AND provider_message_id != '' "
    "AND sent_at IS NOT NULL)"
)

# Terminal states (sent, rejected, cancelled) cannot transition further.
# Editing a pending_approval draft resets it to draft in the service layer.
ALLOWED_FOLLOW_UP_DRAFT_TRANSITIONS: dict[str, frozenset[str]] = {
    FollowUpDraftStatus.DRAFT.value: frozenset(
        {
            FollowUpDraftStatus.DRAFT.value,
            FollowUpDraftStatus.PENDING_APPROVAL.value,
            FollowUpDraftStatus.REJECTED.value,
            FollowUpDraftStatus.CANCELLED.value,
        }
    ),
    FollowUpDraftStatus.PENDING_APPROVAL.value: frozenset(
        {
            FollowUpDraftStatus.DRAFT.value,
            FollowUpDraftStatus.PENDING_APPROVAL.value,
            FollowUpDraftStatus.APPROVED.value,
            FollowUpDraftStatus.REJECTED.value,
            FollowUpDraftStatus.CANCELLED.value,
        }
    ),
    FollowUpDraftStatus.APPROVED.value: frozenset(
        {
            FollowUpDraftStatus.SENT.value,
            FollowUpDraftStatus.FAILED.value,
            FollowUpDraftStatus.CANCELLED.value,
        }
    ),
    FollowUpDraftStatus.FAILED.value: frozenset(
        {
            FollowUpDraftStatus.PENDING_APPROVAL.value,
            FollowUpDraftStatus.REJECTED.value,
            FollowUpDraftStatus.CANCELLED.value,
        }
    ),
    FollowUpDraftStatus.SENT.value: frozenset(),
    FollowUpDraftStatus.REJECTED.value: frozenset(),
    FollowUpDraftStatus.CANCELLED.value: frozenset(),
}


class FollowUpDraft(Base):
    """Workspace-scoped follow-up email draft linked to a canonical ``Lead``.

    A draft can never enter ``status='sent'`` without a non-empty
    ``provider_message_id`` and ``sent_at`` timestamp (enforced by check
    constraint and service logic).
    """

    __tablename__ = "follow_up_drafts"
    __table_args__ = (
        CheckConstraint(
            FOLLOW_UP_DRAFT_STATUS_CHECK_SQL,
            name="ck_follow_up_drafts_status_valid",
        ),
        CheckConstraint(
            SENT_DELIVERY_PROOF_CHECK_SQL,
            name="ck_follow_up_drafts_sent_has_delivery_proof",
        ),
        UniqueConstraint(
            "workspace_id",
            "idempotency_key",
            name="uq_follow_up_drafts_workspace_idempotency",
        ),
        UniqueConstraint(
            "workspace_id",
            "send_idempotency_key",
            name="uq_follow_up_drafts_workspace_send_idempotency",
        ),
        Index("ix_follow_up_drafts_workspace_id", "workspace_id"),
        Index("ix_follow_up_drafts_workspace_lead", "workspace_id", "lead_id"),
        Index("ix_follow_up_drafts_workspace_status", "workspace_id", "status"),
    )

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
    )
    workspace_id: Mapped[str] = mapped_column(String(64), nullable=False)
    lead_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("leads.id", ondelete="CASCADE"),
        nullable=False,
    )

    recipient_email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    subject: Mapped[str] = mapped_column(String(255), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)

    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default=FollowUpDraftStatus.DRAFT.value,
        server_default=FollowUpDraftStatus.DRAFT.value,
    )
    approved_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    sent_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    provider_message_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    sanitized_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    send_idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utcnow,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utcnow,
        onupdate=_utcnow,
        server_default=func.now(),
    )


class AnalyticsDatasetStatus(str, enum.Enum):
    READY = "ready"
    DELETED = "deleted"


ANALYTICS_DATASET_STATUS_VALUES = tuple(s.value for s in AnalyticsDatasetStatus)
ANALYTICS_DATASET_STATUS_CHECK_SQL = "status IN ({})".format(
    ", ".join(f"'{value}'" for value in ANALYTICS_DATASET_STATUS_VALUES)
)


class AnalyticsDataset(Base):
    """Workspace-scoped uploaded CSV/XLSX dataset metadata and profile."""

    __tablename__ = "analytics_datasets"
    __table_args__ = (
        CheckConstraint(
            ANALYTICS_DATASET_STATUS_CHECK_SQL,
            name="ck_analytics_datasets_status_valid",
        ),
        CheckConstraint(
            "file_type IN ('csv', 'xlsx')",
            name="ck_analytics_datasets_file_type_valid",
        ),
        CheckConstraint("file_size_bytes > 0", name="ck_analytics_datasets_size_pos"),
        CheckConstraint("row_count >= 0", name="ck_analytics_datasets_rows_nonneg"),
        CheckConstraint("column_count >= 0", name="ck_analytics_datasets_cols_nonneg"),
        Index("ix_analytics_datasets_workspace_id", "workspace_id"),
        Index("ix_analytics_datasets_workspace_status", "workspace_id", "status"),
        Index("ix_analytics_datasets_workspace_created", "workspace_id", "created_at"),
    )

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
    )
    workspace_id: Mapped[str] = mapped_column(String(64), nullable=False)
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    storage_key: Mapped[str] = mapped_column(String(128), nullable=False)
    file_type: Mapped[str] = mapped_column(String(16), nullable=False)
    file_size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    content_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    sheet_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    available_sheets: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    row_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    column_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    schema_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    profile_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    uploaded_by: Mapped[str] = mapped_column(String(128), nullable=False)
    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default=AnalyticsDatasetStatus.READY.value,
        server_default=AnalyticsDatasetStatus.READY.value,
    )
    deleted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utcnow,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utcnow,
        onupdate=_utcnow,
        server_default=func.now(),
    )


class AnalyticsQueryStatus(str, enum.Enum):
    SUCCESS = "success"
    CLARIFICATION_NEEDED = "clarification_needed"
    UNSUPPORTED = "unsupported"
    REJECTED_UNSAFE = "rejected_unsafe"
    FAILED = "failed"


ANALYTICS_QUERY_STATUS_VALUES = tuple(s.value for s in AnalyticsQueryStatus)
ANALYTICS_QUERY_STATUS_CHECK_SQL = "status IN ({})".format(
    ", ".join(f"'{value}'" for value in ANALYTICS_QUERY_STATUS_VALUES)
)


class AnalyticsQuery(Base):
    """Workspace-scoped analytics query history and bounded result metadata."""

    __tablename__ = "analytics_queries"
    __table_args__ = (
        CheckConstraint(
            ANALYTICS_QUERY_STATUS_CHECK_SQL,
            name="ck_analytics_queries_status_valid",
        ),
        Index("ix_analytics_queries_workspace_dataset", "workspace_id", "dataset_id"),
        Index("ix_analytics_queries_workspace_created", "workspace_id", "created_at"),
    )

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
    )
    dataset_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("analytics_datasets.id", ondelete="CASCADE"),
        nullable=False,
    )
    workspace_id: Mapped[str] = mapped_column(String(64), nullable=False)
    actor_id: Mapped[str] = mapped_column(String(128), nullable=False)
    question: Mapped[str] = mapped_column(Text, nullable=False)
    normalized_plan_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    cache_key: Mapped[str | None] = mapped_column(String(64), nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    result_meta_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    result_payload_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    model_used: Mapped[str | None] = mapped_column(String(128), nullable=True)
    prompt_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utcnow,
        server_default=func.now(),
    )


class User(Base):
    """Authenticated user account (Google OAuth / OIDC)."""

    __tablename__ = "users"
    __table_args__ = (
        UniqueConstraint(
            "oauth_provider",
            "oauth_subject",
            name="uq_users_oauth_provider_subject",
        ),
        Index("ix_users_email", "email"),
    )

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
    )
    email: Mapped[str] = mapped_column(String(320), nullable=False, unique=True)
    email_verified: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default="false",
    )
    display_name: Mapped[str] = mapped_column(String(255), nullable=False)
    avatar_url: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    oauth_provider: Mapped[str] = mapped_column(String(32), nullable=False)
    oauth_subject: Mapped[str] = mapped_column(String(255), nullable=False)
    password_hash: Mapped[str | None] = mapped_column(String(512), nullable=True)
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default="true",
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utcnow,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utcnow,
        onupdate=_utcnow,
        server_default=func.now(),
    )


class Workspace(Base):
    """Logical tenant boundary for workspace-scoped records and RBAC."""

    __tablename__ = "workspaces"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    slug: Mapped[str] = mapped_column(String(128), nullable=False, unique=True)
    is_personal: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default="true",
    )
    created_by_user_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utcnow,
        server_default=func.now(),
    )


class WorkspaceMembership(Base):
    """Server-side RBAC binding between a user, workspace, and role."""

    __tablename__ = "workspace_memberships"
    __table_args__ = (
        UniqueConstraint(
            "user_id",
            "workspace_id",
            "role",
            name="uq_workspace_memberships_user_ws_role",
        ),
        Index("ix_workspace_memberships_user_ws", "user_id", "workspace_id"),
    )

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
    )
    user_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    workspace_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
    )
    role: Mapped[str] = mapped_column(String(32), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utcnow,
        server_default=func.now(),
    )


class OAuthState(Base):
    """Single-use CSRF state + PKCE code_verifier + OIDC nonce record."""

    __tablename__ = "oauth_states"
    __table_args__ = (Index("ix_oauth_states_expires_at", "expires_at"),)

    state_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    provider: Mapped[str] = mapped_column(String(32), nullable=False)
    code_verifier: Mapped[str] = mapped_column(String(128), nullable=False)
    nonce: Mapped[str] = mapped_column(String(128), nullable=False)
    redirect_after: Mapped[str] = mapped_column(String(512), nullable=False, default="/")
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    consumed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utcnow,
        server_default=func.now(),
    )


class UserSession(Base):
    """Server-side revocable session (cookie holds raw opaque token; DB holds SHA-256)."""

    __tablename__ = "user_sessions"
    __table_args__ = (
        Index("ix_user_sessions_user_id", "user_id"),
        Index("ix_user_sessions_expires_at", "expires_at"),
    )

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
    )
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    user_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    workspace_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utcnow,
        server_default=func.now(),
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utcnow,
        server_default=func.now(),
    )


class HandoffStatus(str, enum.Enum):
    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    DISMISSED = "dismissed"


HANDOFF_STATUS_VALUES = tuple(s.value for s in HandoffStatus)
HANDOFF_STATUS_CHECK_SQL = "status IN ({})".format(
    ", ".join(f"'{value}'" for value in HANDOFF_STATUS_VALUES)
)


class HandoffTicket(Base):
    """Human escalation queue item created when confidence is low or user requests a human."""

    __tablename__ = "handoffs"
    __table_args__ = (
        CheckConstraint(HANDOFF_STATUS_CHECK_SQL, name="ck_handoffs_status_valid"),
        Index("ix_handoffs_workspace_status", "workspace_id", "status"),
        Index("ix_handoffs_workspace_created", "workspace_id", "created_at"),
    )

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
    )
    workspace_id: Mapped[str] = mapped_column(String(64), nullable=False)
    conversation_id: Mapped[str] = mapped_column(String(128), nullable=False)
    user_id: Mapped[str] = mapped_column(String(128), nullable=False)
    selected_agent: Mapped[str] = mapped_column(String(32), nullable=False, default="unknown")
    reason: Mapped[str] = mapped_column(String(500), nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    query_excerpt: Mapped[str] = mapped_column(String(1000), nullable=False)
    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default=HandoffStatus.OPEN.value,
        server_default=HandoffStatus.OPEN.value,
    )
    assigned_to: Mapped[str | None] = mapped_column(String(128), nullable=True)
    resolution_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utcnow,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utcnow,
        onupdate=_utcnow,
        server_default=func.now(),
    )


class KnowledgeDocStatus(str, enum.Enum):
    READY = "ready"
    DELETED = "deleted"


KNOWLEDGE_DOC_STATUS_VALUES = tuple(s.value for s in KnowledgeDocStatus)
KNOWLEDGE_DOC_STATUS_CHECK_SQL = "status IN ({})".format(
    ", ".join(f"'{value}'" for value in KNOWLEDGE_DOC_STATUS_VALUES)
)


class KnowledgeDocument(Base):
    """Admin-managed Support RAG PDF document metadata."""

    __tablename__ = "knowledge_docs"
    __table_args__ = (
        CheckConstraint(
            KNOWLEDGE_DOC_STATUS_CHECK_SQL,
            name="ck_knowledge_docs_status_valid",
        ),
        CheckConstraint("file_size_bytes > 0", name="ck_knowledge_docs_size_pos"),
        CheckConstraint("page_count >= 0", name="ck_knowledge_docs_pages_nonneg"),
        CheckConstraint("chunk_count >= 0", name="ck_knowledge_docs_chunks_nonneg"),
        Index("ix_knowledge_docs_workspace_status", "workspace_id", "status"),
    )

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
    )
    workspace_id: Mapped[str] = mapped_column(String(64), nullable=False)
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    storage_key: Mapped[str] = mapped_column(String(128), nullable=False)
    content_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    file_size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    page_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    chunk_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    is_bundled: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default="false",
    )
    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default=KnowledgeDocStatus.READY.value,
        server_default=KnowledgeDocStatus.READY.value,
    )
    uploaded_by: Mapped[str] = mapped_column(String(128), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utcnow,
        server_default=func.now(),
    )


class ChatThreadRecord(Base):
    """Per-user persisted chat session history (strictly scoped by workspace + user)."""

    __tablename__ = "chat_threads"
    __table_args__ = (
        UniqueConstraint(
            "workspace_id",
            "user_id",
            "conversation_id",
            name="uq_chat_threads_owner_conv",
        ),
        Index("ix_chat_threads_owner_updated", "workspace_id", "user_id", "updated_at_ms"),
    )

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
    )
    workspace_id: Mapped[str] = mapped_column(String(64), nullable=False)
    user_id: Mapped[str] = mapped_column(String(128), nullable=False)
    conversation_id: Mapped[str] = mapped_column(String(128), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False, default="New chat")
    dataset_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    last_agent: Mapped[str | None] = mapped_column(String(32), nullable=True)
    is_greeting: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default="false",
    )
    is_general_chat: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default="false",
    )
    handoff_required: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default="false",
    )
    entries_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON,
        nullable=False,
        default=list,
    )
    updated_at_ms: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utcnow,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utcnow,
        onupdate=_utcnow,
        server_default=func.now(),
    )
