"""Workspace-scoped FollowUpDraft create, read, list, and update operations.

Security boundary: every read or write requires an explicit ``workspace_id``
and filters by it. Creating a draft also verifies the target ``lead_id``
belongs to the same ``workspace_id``. This module does not authenticate callers.

Transaction ownership stays with the caller. Functions execute statements and
flush to surface constraints, but they never commit or roll back.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.database.lead_repository import (
    MAX_IDEMPOTENCY_KEY_LENGTH,
    MAX_WORKSPACE_ID_LENGTH,
    get_lead,
)
from app.database.models import FollowUpDraft, FollowUpDraftStatus

ALLOWED_DRAFT_STATUSES = frozenset(status.value for status in FollowUpDraftStatus)

_UPDATABLE_FIELDS = frozenset(
    {
        "recipient_email",
        "subject",
        "body",
        "status",
        "approved_by",
        "approved_at",
        "sent_at",
        "provider_message_id",
        "sanitized_error",
        "send_idempotency_key",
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


def _normalize_idempotency_key(value: str | None, *, field_name: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be a string")
    normalized = value.strip()
    if not normalized:
        raise ValueError(f"{field_name} must not be blank")
    if len(normalized) > MAX_IDEMPOTENCY_KEY_LENGTH:
        raise ValueError(
            f"{field_name} must be at most {MAX_IDEMPOTENCY_KEY_LENGTH} characters"
        )
    return normalized


def _validate_status(status: str | FollowUpDraftStatus) -> str:
    value = status.value if isinstance(status, FollowUpDraftStatus) else status
    if value not in ALLOWED_DRAFT_STATUSES:
        raise ValueError(
            f"invalid follow-up draft status: {value!r}; "
            f"allowed: {sorted(ALLOWED_DRAFT_STATUSES)}"
        )
    return value


def _require_non_blank_text(value: str, *, field_name: str, max_length: int | None = None) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be a string")
    cleaned = value.strip()
    if not cleaned:
        raise ValueError(f"{field_name} must not be blank")
    if max_length is not None and len(cleaned) > max_length:
        raise ValueError(f"{field_name} must be at most {max_length} characters")
    return cleaned


def create_follow_up_draft(
    session: Session,
    *,
    workspace_id: str,
    lead_id: str,
    subject: str,
    body: str,
    recipient_email: str | None = None,
    status: str | FollowUpDraftStatus = FollowUpDraftStatus.DRAFT.value,
    idempotency_key: str | None = None,
) -> FollowUpDraft:
    """Create a follow-up draft for a lead inside ``workspace_id``. Caller commits."""
    ws = _require_workspace_id(workspace_id)
    lead = get_lead(session, workspace_id=ws, lead_id=lead_id)
    if lead is None:
        raise ValueError("lead not found in workspace")

    validated_status = _validate_status(status)
    if validated_status == FollowUpDraftStatus.SENT.value:
        raise ValueError("follow-up draft cannot be created in 'sent' status")

    draft = FollowUpDraft(
        workspace_id=ws,
        lead_id=lead.id,
        recipient_email=recipient_email,
        subject=_require_non_blank_text(subject, field_name="subject", max_length=255),
        body=_require_non_blank_text(body, field_name="body"),
        status=validated_status,
        idempotency_key=_normalize_idempotency_key(
            idempotency_key,
            field_name="idempotency_key",
        ),
    )
    session.add(draft)
    session.flush()
    return draft


def get_follow_up_draft(
    session: Session,
    *,
    workspace_id: str,
    draft_id: str,
) -> FollowUpDraft | None:
    """Return the follow-up draft only when it belongs to ``workspace_id``."""
    ws = _require_workspace_id(workspace_id)
    stmt = select(FollowUpDraft).where(
        FollowUpDraft.id == draft_id,
        FollowUpDraft.workspace_id == ws,
    )
    return session.scalars(stmt).first()


def get_follow_up_draft_by_idempotency_key(
    session: Session,
    *,
    workspace_id: str,
    idempotency_key: str,
) -> FollowUpDraft | None:
    """Return the draft matching ``(workspace_id, idempotency_key)`` if present."""
    ws = _require_workspace_id(workspace_id)
    key = _normalize_idempotency_key(idempotency_key, field_name="idempotency_key")
    if key is None:
        return None
    stmt = select(FollowUpDraft).where(
        FollowUpDraft.workspace_id == ws,
        FollowUpDraft.idempotency_key == key,
    )
    return session.scalars(stmt).first()


def get_follow_up_draft_by_send_idempotency_key(
    session: Session,
    *,
    workspace_id: str,
    send_idempotency_key: str,
) -> FollowUpDraft | None:
    """Return the draft matching ``(workspace_id, send_idempotency_key)`` if present."""
    ws = _require_workspace_id(workspace_id)
    key = _normalize_idempotency_key(
        send_idempotency_key,
        field_name="send_idempotency_key",
    )
    if key is None:
        return None
    stmt = select(FollowUpDraft).where(
        FollowUpDraft.workspace_id == ws,
        FollowUpDraft.send_idempotency_key == key,
    )
    return session.scalars(stmt).first()


def list_follow_up_drafts(
    session: Session,
    *,
    workspace_id: str,
    lead_id: str | None = None,
    status: str | FollowUpDraftStatus | None = None,
    limit: int = 100,
    offset: int = 0,
) -> list[FollowUpDraft]:
    """List follow-up drafts inside ``workspace_id``, newest first."""
    ws = _require_workspace_id(workspace_id)
    if limit < 1 or limit > 500:
        raise ValueError("limit must be between 1 and 500")
    if offset < 0:
        raise ValueError("offset must not be negative")
    stmt = select(FollowUpDraft).where(FollowUpDraft.workspace_id == ws)
    if lead_id is not None:
        stmt = stmt.where(FollowUpDraft.lead_id == lead_id)
    if status is not None:
        stmt = stmt.where(FollowUpDraft.status == _validate_status(status))
    stmt = (
        stmt.order_by(FollowUpDraft.created_at.desc(), FollowUpDraft.id)
        .limit(limit)
        .offset(offset)
    )
    return list(session.scalars(stmt).all())


def count_follow_up_drafts(
    session: Session,
    *,
    workspace_id: str,
    lead_id: str | None = None,
    status: str | FollowUpDraftStatus | None = None,
) -> int:
    """Count follow-up drafts matching workspace and optional filters."""
    ws = _require_workspace_id(workspace_id)
    stmt = select(func.count()).select_from(FollowUpDraft).where(
        FollowUpDraft.workspace_id == ws
    )
    if lead_id is not None:
        stmt = stmt.where(FollowUpDraft.lead_id == lead_id)
    if status is not None:
        stmt = stmt.where(FollowUpDraft.status == _validate_status(status))
    return int(session.scalar(stmt) or 0)


def update_follow_up_draft(
    session: Session,
    *,
    workspace_id: str,
    draft_id: str,
    changes: Mapping[str, Any] | None = None,
    **fields: Any,
) -> FollowUpDraft | None:
    """Update a follow-up draft inside ``workspace_id``. Caller commits."""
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
    if "subject" in merged:
        merged["subject"] = _require_non_blank_text(
            merged["subject"],
            field_name="subject",
            max_length=255,
        )
    if "body" in merged:
        merged["body"] = _require_non_blank_text(merged["body"], field_name="body")
    if "send_idempotency_key" in merged:
        merged["send_idempotency_key"] = _normalize_idempotency_key(
            merged["send_idempotency_key"],
            field_name="send_idempotency_key",
        )

    if not merged:
        return get_follow_up_draft(session, workspace_id=ws, draft_id=draft_id)

    stmt = (
        update(FollowUpDraft)
        .where(FollowUpDraft.id == draft_id, FollowUpDraft.workspace_id == ws)
        .values(**merged)
        .execution_options(synchronize_session="fetch")
    )
    result = session.execute(stmt)
    if result.rowcount == 0:
        return None
    session.flush()
    return get_follow_up_draft(session, workspace_id=ws, draft_id=draft_id)
