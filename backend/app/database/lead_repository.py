"""Workspace-scoped Lead create, read, list and update operations.

Security boundary: every read or write requires an explicit ``workspace_id``
and filters by it. This module does not authenticate callers. API routes must
derive ``workspace_id`` from an authenticated and authorised principal, never
from a client-supplied value alone.

Transaction ownership stays with the caller. Functions execute statements and
flush to surface constraints, but they never commit or roll back.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.database.models import Lead, LeadStatus

ALLOWED_STATUSES = frozenset(status.value for status in LeadStatus)
MAX_WORKSPACE_ID_LENGTH = 64

_UPDATABLE_FIELDS = frozenset(
    {
        "contact_name",
        "contact_email",
        "contact_phone",
        "company",
        "interest",
        "budget",
        "timeline",
        "lead_score",
        "scoring_breakdown",
        "status",
        "source",
    }
)


def _require_workspace_id(workspace_id: str) -> str:
    if not isinstance(workspace_id, str):
        raise ValueError("workspace_id must be a string")
    ws = workspace_id.strip()
    if not ws:
        raise ValueError("workspace_id must not be blank")
    if len(ws) > MAX_WORKSPACE_ID_LENGTH:
        raise ValueError(
            f"workspace_id must be at most {MAX_WORKSPACE_ID_LENGTH} characters"
        )
    return ws


def _validate_status(status: str | LeadStatus) -> str:
    value = status.value if isinstance(status, LeadStatus) else status
    if value not in ALLOWED_STATUSES:
        raise ValueError(
            f"invalid lead status: {value!r}; allowed: {sorted(ALLOWED_STATUSES)}"
        )
    return value


def create_lead(
    session: Session,
    *,
    workspace_id: str,
    contact_name: str | None = None,
    contact_email: str | None = None,
    contact_phone: str | None = None,
    company: str | None = None,
    interest: str | None = None,
    budget: str | None = None,
    timeline: str | None = None,
    lead_score: float | None = None,
    scoring_breakdown: dict[str, Any] | None = None,
    status: str | LeadStatus = LeadStatus.NEW.value,
    source: str | None = None,
) -> Lead:
    """Create a lead inside the given workspace. The caller commits."""
    ws = _require_workspace_id(workspace_id)
    lead = Lead(
        workspace_id=ws,
        contact_name=contact_name,
        contact_email=contact_email,
        contact_phone=contact_phone,
        company=company,
        interest=interest,
        budget=budget,
        timeline=timeline,
        lead_score=lead_score,
        scoring_breakdown=scoring_breakdown,
        status=_validate_status(status),
        source=source,
    )
    session.add(lead)
    session.flush()
    return lead


def get_lead(
    session: Session,
    *,
    workspace_id: str,
    lead_id: str,
) -> Lead | None:
    """Return the lead only when it belongs to the given workspace."""
    ws = _require_workspace_id(workspace_id)
    stmt = select(Lead).where(Lead.id == lead_id, Lead.workspace_id == ws)
    return session.scalars(stmt).first()


def list_leads(
    session: Session,
    *,
    workspace_id: str,
    status: str | LeadStatus | None = None,
    limit: int = 100,
    offset: int = 0,
) -> list[Lead]:
    """List leads inside the given workspace, newest first."""
    ws = _require_workspace_id(workspace_id)
    if limit < 1 or limit > 500:
        raise ValueError("limit must be between 1 and 500")
    if offset < 0:
        raise ValueError("offset must not be negative")
    stmt = select(Lead).where(Lead.workspace_id == ws)
    if status is not None:
        stmt = stmt.where(Lead.status == _validate_status(status))
    stmt = (
        stmt.order_by(Lead.created_at.desc(), Lead.id)
        .limit(limit)
        .offset(offset)
    )
    return list(session.scalars(stmt).all())


def update_lead(
    session: Session,
    *,
    workspace_id: str,
    lead_id: str,
    changes: Mapping[str, Any] | None = None,
    **fields: Any,
) -> Lead | None:
    """Update a lead inside the given workspace.

    The SQL UPDATE statement constrains both ``id`` and ``workspace_id``.
    Returns ``None`` when the lead does not exist in that workspace.
    ``workspace_id`` and ``id`` cannot be changed. The caller commits.
    """
    ws = _require_workspace_id(workspace_id)

    merged: dict[str, Any] = dict(changes) if changes is not None else {}
    duplicate = set(merged) & set(fields)
    if duplicate:
        raise ValueError(f"duplicate update fields: {sorted(duplicate)}")
    merged.update(fields)

    unknown = set(merged) - _UPDATABLE_FIELDS
    if unknown:
        raise ValueError(f"fields cannot be updated: {sorted(unknown)}")
    if "status" in merged:
        merged["status"] = _validate_status(merged["status"])

    if not merged:
        return get_lead(session, workspace_id=ws, lead_id=lead_id)

    stmt = (
        update(Lead)
        .where(Lead.id == lead_id, Lead.workspace_id == ws)
        .values(**merged)
        .execution_options(synchronize_session="fetch")
    )
    result = session.execute(stmt)
    if result.rowcount == 0:
        return None
    session.flush()
    return get_lead(session, workspace_id=ws, lead_id=lead_id)
