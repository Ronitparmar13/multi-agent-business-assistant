"""Workspace-scoped Human Hand-off Queue API (``/api/v1/handoffs``)."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.agents.sales_agent.auth import ActorContext
from app.api.dependencies import get_current_actor, get_runtime_settings
from app.core.config import Settings
from app.core.oauth import resolve_inbox_workspace_id
from app.database.models import HandoffStatus, HandoffTicket
from app.database.session import get_db

router = APIRouter(prefix="/api/v1/handoffs", tags=["handoffs"])

_MANAGER_ROLES = frozenset({"admin", "owner"})


class CreateHandoffRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    conversation_id: str = Field(..., min_length=1, max_length=128)
    query: str = Field(..., min_length=1, max_length=2000)
    reason: str = Field(default="User requested human assistance.", max_length=500)
    selected_agent: str = Field(default="unknown", max_length=32)


class UpdateHandoffRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["open", "in_review", "resolved", "dismissed"]
    resolution_note: str | None = Field(default=None, max_length=2000)


def _require_handoff_manager(actor: ActorContext) -> None:
    if not ({r.lower() for r in actor.roles} & _MANAGER_ROLES):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin or owner role is required to manage the hand-off queue.",
        )


def _serialize_ticket(row: HandoffTicket) -> dict:
    return {
        "id": row.id,
        "workspace_id": row.workspace_id,
        "conversation_id": row.conversation_id,
        "user_id": row.user_id,
        "selected_agent": row.selected_agent,
        "reason": row.reason,
        "summary": row.summary,
        "query_excerpt": row.query_excerpt,
        "status": row.status,
        "assigned_to": row.assigned_to,
        "resolution_note": row.resolution_note,
        "resolved_at": row.resolved_at.isoformat() if row.resolved_at else None,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


def create_handoff_ticket_record(
    db: Session,
    *,
    workspace_id: str,
    conversation_id: str,
    user_id: str,
    selected_agent: str,
    reason: str,
    query: str,
) -> HandoffTicket:
    excerpt = query.strip()[:980]
    safe_reason = (reason or "Escalated for human review.").strip()[:490]
    summary = (
        f"Escalation from {selected_agent}: {safe_reason} "
        f"(excerpt: \"{excerpt[:220]}{'...' if len(excerpt) > 220 else ''}\")"
    )
    ticket = HandoffTicket(
        workspace_id=workspace_id,
        conversation_id=conversation_id[:128],
        user_id=user_id[:128],
        selected_agent=(selected_agent or "unknown")[:32],
        reason=safe_reason,
        summary=summary,
        query_excerpt=excerpt,
        status=HandoffStatus.OPEN.value,
    )
    db.add(ticket)
    db.flush()
    return ticket


@router.post("", status_code=status.HTTP_201_CREATED)
def create_handoff(
    payload: CreateHandoffRequest,
    actor: ActorContext = Depends(get_current_actor),
    settings: Settings = Depends(get_runtime_settings),
    db: Session = Depends(get_db),
) -> dict:
    inbox_ws = resolve_inbox_workspace_id(
        db,
        actor_workspace_id=actor.workspace_id,
        actor_roles=actor.roles,
        settings=settings,
    )
    ticket = create_handoff_ticket_record(
        db,
        workspace_id=inbox_ws,
        conversation_id=payload.conversation_id,
        user_id=actor.actor_id,
        selected_agent=payload.selected_agent,
        reason=payload.reason,
        query=payload.query,
    )
    db.commit()
    db.refresh(ticket)
    return _serialize_ticket(ticket)


@router.get("")
def list_handoffs(
    status_filter: str | None = Query(default=None, alias="status"),
    limit: int = Query(default=50, ge=1, le=200),
    actor: ActorContext = Depends(get_current_actor),
    db: Session = Depends(get_db),
) -> dict:
    _require_handoff_manager(actor)
    stmt = select(HandoffTicket).where(
        HandoffTicket.workspace_id == actor.workspace_id
    )
    if status_filter:
        stmt = stmt.where(HandoffTicket.status == status_filter.strip().lower())
    rows = db.execute(
        stmt.order_by(HandoffTicket.created_at.desc()).limit(limit)
    ).scalars().all()
    open_count = db.execute(
        select(func.count(HandoffTicket.id)).where(
            HandoffTicket.workspace_id == actor.workspace_id,
            HandoffTicket.status == HandoffStatus.OPEN.value,
        )
    ).scalar_one()
    return {
        "items": [_serialize_ticket(r) for r in rows],
        "open_count": int(open_count),
    }


@router.patch("/{ticket_id}")
def update_handoff(
    ticket_id: str,
    payload: UpdateHandoffRequest,
    actor: ActorContext = Depends(get_current_actor),
    db: Session = Depends(get_db),
) -> dict:
    _require_handoff_manager(actor)
    ticket = db.execute(
        select(HandoffTicket).where(
            HandoffTicket.id == ticket_id,
            HandoffTicket.workspace_id == actor.workspace_id,
        )
    ).scalar_one_or_none()
    if ticket is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Handoff ticket not found.",
        )
    ticket.status = payload.status
    if payload.status in {HandoffStatus.IN_REVIEW.value, HandoffStatus.RESOLVED.value}:
        ticket.assigned_to = actor.actor_id[:128]
    if payload.resolution_note is not None:
        ticket.resolution_note = payload.resolution_note.strip()[:2000]
    if payload.status in {HandoffStatus.RESOLVED.value, HandoffStatus.DISMISSED.value}:
        ticket.resolved_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(ticket)
    return _serialize_ticket(ticket)
