
"""Workspace- and user-scoped persistence for long-term memory records.

Transaction ownership stays with the caller. Repository functions flush
changes but never commit or roll back.
"""

from __future__ import annotations

import json
import uuid
import hashlib
import re

from datetime import datetime, timezone
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database.models import (
    Conversation,
    ConversationMessage,
    MemoryRecord,
    MemoryVectorOutbox,
)

MAX_WORKSPACE_ID_LENGTH = 64
MAX_USER_ID_LENGTH = 128
MAX_SOURCE_AGENT_LENGTH = 32
MAX_MEMORY_TYPE_LENGTH = 64


def _require_text(
    value: str,
    *,
    field_name: str,
    max_length: int,
) -> str:
    """Validate and normalize a required string."""
    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be a string")

    normalized = value.strip()

    if not normalized:
        raise ValueError(f"{field_name} must not be blank")

    if len(normalized) > max_length:
        raise ValueError(
            f"{field_name} must be at most {max_length} characters"
        )

    return normalized


def _require_scope(
    workspace_id: str,
    user_id: str,
) -> tuple[str, str]:
    """Validate the workspace and user ownership scope."""
    return (
        _require_text(
            workspace_id,
            field_name="workspace_id",
            max_length=MAX_WORKSPACE_ID_LENGTH,
        ),
        _require_text(
            user_id,
            field_name="user_id",
            max_length=MAX_USER_ID_LENGTH,
        ),
    )

def build_memory_dedup_key(
    workspace_id: str,
    user_id: str,
    memory_type: str,
    content: str,
) -> str:
    """Build a deterministic fingerprint scoped to a user and workspace."""
    ws, uid = _require_scope(workspace_id, user_id)

    kind = _require_text(
        memory_type,
        field_name="memory_type",
        max_length=MAX_MEMORY_TYPE_LENGTH,
    )

    if not isinstance(content, str) or not content.strip():
        raise ValueError("content must not be blank")

    normalized_content = re.sub(
        r"\s+",
        " ",
        content.strip(),
    ).casefold()

    identity = json.dumps(
        [ws, uid, kind, normalized_content],
        ensure_ascii=False,
        separators=(",", ":"),
    )

    return hashlib.sha256(identity.encode("utf-8")).hexdigest()

def find_active_duplicate(
    session: Session,
    *,
    workspace_id: str,
    user_id: str,
    memory_type: str,
    dedup_key: str,
) -> MemoryRecord | None:
    """Find an equivalent active memory within the owner's scope."""
    ws, uid = _require_scope(workspace_id, user_id)

    kind = _require_text(
        memory_type,
        field_name="memory_type",
        max_length=MAX_MEMORY_TYPE_LENGTH,
    )

    # Fast path: look for the canonical fingerprint.
    existing = session.scalar(
        select(MemoryRecord).where(
            MemoryRecord.workspace_id == ws,
            MemoryRecord.user_id == uid,
            MemoryRecord.memory_type == kind,
            MemoryRecord.dedup_key == dedup_key,
            MemoryRecord.is_active.is_(True),
        )
    )

    if existing is not None:
        return existing

    # Compatibility path: recognize historical duplicates that received
    # separate fingerprints during the migration.
    candidates = session.scalars(
        select(MemoryRecord).where(
            MemoryRecord.workspace_id == ws,
            MemoryRecord.user_id == uid,
            MemoryRecord.memory_type == kind,
            MemoryRecord.is_active.is_(True),
        )
    ).all()

    for candidate in candidates:
        candidate_key = build_memory_dedup_key(
            candidate.workspace_id,
            candidate.user_id,
            candidate.memory_type,
            candidate.content,
        )

        if candidate_key == dedup_key:
            return candidate

    return None

def _validate_source_links(
    session: Session,
    *,
    workspace_id: str,
    user_id: str,
    source_conversation_id: str | None,
    source_message_id: str | None,
) -> None:
    """Ensure linked conversation and message belong to the same owner."""
    if source_conversation_id is not None:
        conversation_id = _require_text(
            source_conversation_id,
            field_name="source_conversation_id",
            max_length=36,
        )

        conversation = session.scalar(
            select(Conversation).where(
                Conversation.id == conversation_id,
                Conversation.workspace_id == workspace_id,
                Conversation.user_id == user_id,
            )
        )

        if conversation is None:
            raise ValueError(
                "Source conversation does not belong to this user "
                "and workspace"
            )

    if source_message_id is not None:
        message_id = _require_text(
            source_message_id,
            field_name="source_message_id",
            max_length=36,
        )

        conditions = [
            ConversationMessage.id == message_id,
            ConversationMessage.workspace_id == workspace_id,
            ConversationMessage.user_id == user_id,
        ]

        if source_conversation_id is not None:
            conditions.append(
                ConversationMessage.conversation_id
                == source_conversation_id
            )

        message = session.scalar(
            select(ConversationMessage).where(*conditions)
        )

        if message is None:
            raise ValueError(
                "Source message does not belong to this user, "
                "workspace, and conversation"
            )


def _stable_record_id(*parts: str) -> str:
    """Generate a deterministic UUID from scoped external identifiers."""
    identity = json.dumps(parts, ensure_ascii=False, separators=(",", ":"))
    return str(uuid.uuid5(uuid.NAMESPACE_URL, identity))


def get_or_create_conversation(
    session: Session,
    *,
    workspace_id: str,
    user_id: str,
    external_conversation_id: str,
    title: str | None = None,
) -> Conversation:
    """Get or create a conversation within the authenticated ownership scope."""

    ws, uid = _require_scope(workspace_id, user_id)

    external_id = _require_text(
        external_conversation_id,
        field_name="external_conversation_id",
        max_length=128,
    )

    conversation_id = _stable_record_id(
        "conversation",
        ws,
        uid,
        external_id,
    )

    conversation = session.scalar(
        select(Conversation).where(
            Conversation.id == conversation_id,
            Conversation.workspace_id == ws,
            Conversation.user_id == uid,
        )
    )

    if conversation is not None:
        return conversation

    clean_title = title.strip()[:255] if title and title.strip() else None

    conversation = Conversation(
        id=conversation_id,
        workspace_id=ws,
        user_id=uid,
        title=clean_title,
    )

    session.add(conversation)
    session.flush()

    return conversation


def create_conversation_message(
    session: Session,
    *,
    workspace_id: str,
    user_id: str,
    conversation_id: str,
    external_message_id: str,
    role: str,
    content: str,
    source_agent: str | None = None,
) -> ConversationMessage:
    """Persist one message, scoped to its conversation owner."""

    ws, uid = _require_scope(workspace_id, user_id)

    if role not in {"user", "assistant"}:
        raise ValueError("role must be 'user' or 'assistant'")

    if not isinstance(content, str):
        raise ValueError("content must be a string")

    if role == "user" and not content.strip():
        raise ValueError("user message must not be blank")

    if source_agent is not None:
        source_agent = _require_text(
            source_agent,
            field_name="source_agent",
            max_length=MAX_SOURCE_AGENT_LENGTH,
        )

    conversation = session.scalar(
        select(Conversation).where(
            Conversation.id == conversation_id,
            Conversation.workspace_id == ws,
            Conversation.user_id == uid,
        )
    )

    if conversation is None:
        raise ValueError(
            "Conversation does not belong to this user and workspace"
        )

    external_id = _require_text(
        external_message_id,
        field_name="external_message_id",
        max_length=128,
    )

    stored_message_id = _stable_record_id(
        "message",
        ws,
        uid,
        conversation.id,
        role,
        external_id,
    )

    existing = session.scalar(
        select(ConversationMessage).where(
            ConversationMessage.message_id == stored_message_id,
            ConversationMessage.workspace_id == ws,
            ConversationMessage.user_id == uid,
        )
    )

    if existing is not None:
        if existing.conversation_id != conversation.id:
            raise ValueError("Message identifier belongs to another conversation")
        return existing

    message = ConversationMessage(
        conversation_id=conversation.id,
        workspace_id=ws,
        user_id=uid,
        role=role,
        content=content,
        source_agent=source_agent,
        message_id=stored_message_id,
    )

    session.add(message)
    session.flush()

    return message

def create_memory(
    session: Session,
    *,
    workspace_id: str,
    user_id: str,
    source_agent: str,
    memory_type: str,
    content: str,
    confidence: float = 0.8,
    source_conversation_id: str | None = None,
    source_message_id: str | None = None,
    memory_id: str | None = None,
    dedup_key: str | None = None,
) -> MemoryRecord:
    """Create a memory record. The caller commits the transaction."""
    ws, uid = _require_scope(workspace_id, user_id)

    agent = _require_text(
        source_agent,
        field_name="source_agent",
        max_length=MAX_SOURCE_AGENT_LENGTH,
    )

    kind = _require_text(
        memory_type,
        field_name="memory_type",
        max_length=MAX_MEMORY_TYPE_LENGTH,
    )

    if not isinstance(content, str) or not content.strip():
        raise ValueError("content must not be blank")

    if isinstance(confidence, bool) or not isinstance(
        confidence, (int, float)
    ):
        raise ValueError("confidence must be a number")

    if not 0.0 <= confidence <= 1.0:
        raise ValueError("confidence must be between 0 and 1")

    # Validate the optional deduplication fingerprint.
    if dedup_key is not None:
        dedup_key = _require_text(
            dedup_key,
            field_name="dedup_key",
            max_length=64,
        )

        if len(dedup_key) != 64:
            raise ValueError(
                "dedup_key must contain exactly 64 characters"
            )

    _validate_source_links(
        session,
        workspace_id=ws,
        user_id=uid,
        source_conversation_id=source_conversation_id,
        source_message_id=source_message_id,
    )

    record_id = memory_id or str(uuid.uuid4())

    record_id = _require_text(
        record_id,
        field_name="memory_id",
        max_length=36,
    )

    record = MemoryRecord(
        id=record_id,
        workspace_id=ws,
        user_id=uid,
        source_agent=agent,
        memory_type=kind,
        content=content.strip(),
        dedup_key=dedup_key,
        confidence=float(confidence),
        source_conversation_id=source_conversation_id,
        source_message_id=source_message_id,
        chroma_id=record_id,
        is_active=True,
    )

    session.add(record)
    session.flush()

    return record

def get_memory(
    session: Session,
    *,
    workspace_id: str,
    user_id: str,
    memory_id: str,
    active_only: bool = True,
) -> MemoryRecord | None:
    """Retrieve a memory only within the specified user and workspace."""
    ws, uid = _require_scope(workspace_id, user_id)

    record_id = _require_text(
        memory_id,
        field_name="memory_id",
        max_length=36,
    )

    conditions = [
        MemoryRecord.id == record_id,
        MemoryRecord.workspace_id == ws,
        MemoryRecord.user_id == uid,
    ]

    if active_only:
        conditions.append(MemoryRecord.is_active.is_(True))

    return session.scalar(
        select(MemoryRecord).where(*conditions)
    )


def list_memories(
    session: Session,
    *,
    workspace_id: str,
    user_id: str,
    active_only: bool = True,
    limit: int = 100,
    offset: int = 0,
) -> list[MemoryRecord]:
    """List memories for one user in one workspace, newest first."""
    ws, uid = _require_scope(workspace_id, user_id)

    if isinstance(limit, bool) or not isinstance(limit, int):
        raise ValueError("limit must be an integer")

    if limit < 1 or limit > 500:
        raise ValueError("limit must be between 1 and 500")

    if isinstance(offset, bool) or not isinstance(offset, int):
        raise ValueError("offset must be an integer")

    if offset < 0:
        raise ValueError("offset must not be negative")

    stmt = select(MemoryRecord).where(
        MemoryRecord.workspace_id == ws,
        MemoryRecord.user_id == uid,
    )

    if active_only:
        stmt = stmt.where(MemoryRecord.is_active.is_(True))

    stmt = (
        stmt.order_by(
            MemoryRecord.created_at.desc(),
            MemoryRecord.id,
        )
        .limit(limit)
        .offset(offset)
    )

    return list(session.scalars(stmt).all())


def deactivate_memory(
    session: Session,
    *,
    workspace_id: str,
    user_id: str,
    memory_id: str,
) -> MemoryRecord | None:
    """Deactivate a memory within its owner scope. The caller commits."""

    record = get_memory(
        session,
        workspace_id=workspace_id,
        user_id=user_id,
        memory_id=memory_id,
        active_only=False,
    )

    if record is None:
        return None

    if not record.is_active:
        return record

    record.is_active = False

    # Release the unique fingerprint so the memory can be saved again.
    record.dedup_key = None

    session.flush()

    return record

def create_vector_outbox_event(
    session: Session,
    *,
    workspace_id: str,
    user_id: str,
    memory_id: str,
    operation: str,
) -> MemoryVectorOutbox:
    """Create a pending vector synchronization event."""

    ws, uid = _require_scope(workspace_id, user_id)

    memory_id = _require_text(
        memory_id,
        field_name="memory_id",
        max_length=36,
    )

    memory_record = session.scalar(
        select(MemoryRecord).where(
            MemoryRecord.id == memory_id,
            MemoryRecord.workspace_id == ws,
            MemoryRecord.user_id == uid,
        )
    )

    if memory_record is None:
        raise ValueError(
            "Memory record does not belong to this user and workspace"
        )

    if operation not in {"upsert", "delete"}:
        raise ValueError("operation must be 'upsert' or 'delete'")

    event = MemoryVectorOutbox(
        memory_id=memory_id,
        workspace_id=ws,
        user_id=uid,
        operation=operation,
        status="pending",
        attempt_count=0,
    )

    session.add(event)
    session.flush()

    return event


def list_pending_vector_outbox(
    session: Session,
    *,
    workspace_id: str,
    user_id: str,
    limit: int = 50,
) -> list[MemoryVectorOutbox]:
    """Return pending events belonging to one authenticated owner."""

    ws, uid = _require_scope(workspace_id, user_id)

    if isinstance(limit, bool) or not isinstance(limit, int):
        raise ValueError("limit must be an integer")

    if limit < 1 or limit > 500:
        raise ValueError("limit must be between 1 and 500")

    stmt = (
        select(MemoryVectorOutbox)
        .where(
            MemoryVectorOutbox.workspace_id == ws,
            MemoryVectorOutbox.user_id == uid,
            MemoryVectorOutbox.status == "pending",
        )
        .order_by(
            MemoryVectorOutbox.created_at.asc(),
            MemoryVectorOutbox.id.asc(),
        )
        .limit(limit)
    )

    return list(session.scalars(stmt).all())

def mark_vector_outbox_processed(
    session: Session,
    *,
    event_id: str,
    workspace_id: str,
    user_id: str,
) -> bool:
    """Mark an event as successfully synchronized."""

    event_id = _require_text(
        event_id,
        field_name="event_id",
        max_length=36,
    )

    ws, uid = _require_scope(workspace_id, user_id)

    event = session.scalar(
        select(MemoryVectorOutbox).where(
            MemoryVectorOutbox.id == event_id,
            MemoryVectorOutbox.workspace_id == ws,
            MemoryVectorOutbox.user_id == uid,
        )
    )

    if event is None:
        return False

    if event.status == "processed":
        return True

    event.status = "processed"
    event.processed_at = datetime.now(timezone.utc)
    event.last_error = None

    session.flush()

    return True


def record_vector_outbox_failure(
    session: Session,
    *,
    event_id: str,
    workspace_id: str,
    user_id: str,
    error: Exception,
) -> bool:
    """Record a failed attempt while keeping the event pending."""

    event_id = _require_text(
        event_id,
        field_name="event_id",
        max_length=36,
    )

    ws, uid = _require_scope(workspace_id, user_id)

    event = session.scalar(
        select(MemoryVectorOutbox).where(
            MemoryVectorOutbox.id == event_id,
            MemoryVectorOutbox.workspace_id == ws,
            MemoryVectorOutbox.user_id == uid,
        )
    )

    if event is None or event.status != "pending":
        return False

    event.attempt_count += 1

    # Store the exception type, not its potentially sensitive message.
    event.last_error = type(error).__name__[:255]
    event.status = "pending"

    session.flush()

    return True