"""Shared ORM models. Sales must reuse ``Lead``; do not define another copy."""

from __future__ import annotations

import enum
import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import (
    JSON,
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


class Conversation(Base):
    """Workspace- and user-scoped conversation."""

    __tablename__ = "conversations"
    __table_args__ = (
        UniqueConstraint(
            "workspace_id",
            "user_id",
            "id",
            name="uq_conversations_workspace_user_id",
        ),
        Index(
            "ix_conversations_workspace_user",
            "workspace_id",
            "user_id",
        ),
    )

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
    )
    workspace_id: Mapped[str] = mapped_column(String(64), nullable=False)
    user_id: Mapped[str] = mapped_column(String(128), nullable=False)

    title: Mapped[str | None] = mapped_column(String(255), nullable=True)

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


class ConversationMessage(Base):
    """Persistent user and assistant conversation messages."""

    __tablename__ = "conversation_messages"
    __table_args__ = (
        CheckConstraint(
            "role IN ('user', 'assistant')",
            name="ck_conversation_messages_role_valid",
        ),
        Index(
            "ix_conversation_messages_workspace_conversation",
            "workspace_id",
            "conversation_id",
        ),
        Index(
            "ix_conversation_messages_workspace_user_created",
            "workspace_id",
            "user_id",
            "created_at",
        ),
    )

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
    )
    conversation_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("conversations.id", ondelete="CASCADE"),
        nullable=False,
    )
    workspace_id: Mapped[str] = mapped_column(String(64), nullable=False)
    user_id: Mapped[str] = mapped_column(String(128), nullable=False)

    role: Mapped[str] = mapped_column(String(16), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    source_agent: Mapped[str | None] = mapped_column(
        String(32),
        nullable=True,
    )
    message_id: Mapped[str] = mapped_column(
        String(36),
        nullable=False,
        unique=True,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utcnow,
        server_default=func.now(),
    )


class MemoryRecord(Base):
    """Long-term semantic memory shared by authorized agents."""


    __tablename__ = "memory_records"
    __table_args__ = (
        CheckConstraint(
            "confidence >= 0.0 AND confidence <= 1.0",
            name="ck_memory_records_confidence_valid",
        ),
        UniqueConstraint(
            "workspace_id",
            "user_id",
            "dedup_key",
            name="uq_memory_records_owner_dedup_key",
        ),
        Index(
            "ix_memory_records_workspace_user_active",
            "workspace_id",
            "user_id",
            "is_active",
        ),
        Index(
            "ix_memory_records_workspace_source_agent",
            "workspace_id",
            "source_agent",
        ),
    )

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
    )
    workspace_id: Mapped[str] = mapped_column(String(64), nullable=False)
    user_id: Mapped[str] = mapped_column(String(128), nullable=False)

    source_agent: Mapped[str] = mapped_column(String(32), nullable=False)
    memory_type: Mapped[str] = mapped_column(String(64), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)

    dedup_key: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
    )

    source_conversation_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("conversations.id", ondelete="SET NULL"),
        nullable=True,
    )
    source_message_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("conversation_messages.id", ondelete="SET NULL"),
        nullable=True,
    )

    confidence: Mapped[float] = mapped_column(
        Float,
        nullable=False,
        default=0.8,
    )
    chroma_id: Mapped[str] = mapped_column(
        String(36),
        nullable=False,
        unique=True,
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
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


class MemoryVectorOutbox(Base):
    """Durable queue for synchronizing SQL memories with ChromaDB."""

    __tablename__ = "memory_vector_outbox"

    __table_args__ = (
        CheckConstraint(
            "operation IN ('upsert', 'delete')",
            name="ck_memory_vector_outbox_operation_valid",
        ),
        CheckConstraint(
            "status IN ('pending', 'processed')",
            name="ck_memory_vector_outbox_status_valid",
        ),
        CheckConstraint(
            "attempt_count >= 0",
            name="ck_memory_vector_outbox_attempts_valid",
        ),
        Index(
            "ix_memory_vector_outbox_owner_status_created",
            "workspace_id",
            "user_id",
            "status",
            "created_at",
        ),
        Index(
            "ix_memory_vector_outbox_memory_id",
            "memory_id",
        ),
    )

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
    )

    # Intentionally no foreign key: a delete event must survive
    # even if its corresponding memory row is physically removed.
    memory_id: Mapped[str] = mapped_column(
        String(36),
        nullable=False,
    )

    workspace_id: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
    )

    user_id: Mapped[str] = mapped_column(
        String(128),
        nullable=False,
    )

    operation: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
    )

    status: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        default="pending",
        server_default="pending",
    )

    attempt_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default="0",
    )

    last_error: Mapped[str | None] = mapped_column(
        String(255),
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

    processed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )