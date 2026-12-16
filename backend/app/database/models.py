"""Shared ORM models. Sales must reuse ``Lead``; do not define another copy."""

from __future__ import annotations

import enum
import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import JSON, CheckConstraint, DateTime, Float, Index, String, Text, func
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
