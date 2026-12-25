
"""Authorized shared-memory service for all business assistant agents."""

from __future__ import annotations

import logging
import uuid
from typing import Any

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.agents.sales_agent.auth import (
    ActorContext,
    READ_ALLOWED_ROLES,
    LEAD_WRITE_ALLOWED_ROLES,
    authorize_actor,
)
from app.core.config import get_settings
from app.services.memory.chroma_store import get_memory_chroma_store
from app.services.memory.extractor import extract_memories
from app.services.memory.repository import (
    build_memory_dedup_key,
    create_memory,
    create_vector_outbox_event,
    deactivate_memory,
    find_active_duplicate,
    get_memory,
    list_memories,
    list_pending_vector_outbox,
    mark_vector_outbox_processed,
    record_vector_outbox_failure,
)

logger = logging.getLogger(__name__)


class MemoryService:
    """Coordinate authorized SQL and ChromaDB memory operations."""

    def __init__(self) -> None:
        self._chroma_store = get_memory_chroma_store()

    @staticmethod
    def _authorize_read(actor: ActorContext) -> tuple[str, str]:
        workspace_id = authorize_actor(
            actor,
            actor.workspace_id if isinstance(actor, ActorContext) else None,
            allowed_roles=READ_ALLOWED_ROLES,
            action="memory.read",
        )
        return workspace_id, actor.actor_id.strip()

    @staticmethod
    def _authorize_write(actor: ActorContext) -> tuple[str, str]:
        workspace_id = authorize_actor(
            actor,
            actor.workspace_id if isinstance(actor, ActorContext) else None,
            allowed_roles=LEAD_WRITE_ALLOWED_ROLES,
            action="memory.write",
        )
        return workspace_id, actor.actor_id.strip()

    @staticmethod
    def _memory_result(record: Any) -> dict[str, Any]:
        """Return the established memory response structure."""
        return {
            "memory_id": record.id,
            "memory_type": record.memory_type,
            "content": record.content,
            "confidence": record.confidence,
        }

    def retrieve_memories(
        self,
        session: Session,
        *,
        actor: ActorContext,
        query: str,
        top_k: int | None = None,
    ) -> list[dict[str, Any]]:
        """Retrieve active memories belonging to the authenticated actor."""
        settings = get_settings()

        if not settings.memory_enabled:
            return []

        workspace_id, user_id = self._authorize_read(actor)

        vector_results = self._chroma_store.search_memories(
            query=query,
            workspace_id=workspace_id,
            user_id=user_id,
            top_k=top_k,
        )

        memories: list[dict[str, Any]] = []

        for result in vector_results:
            record = get_memory(
                session,
                workspace_id=workspace_id,
                user_id=user_id,
                memory_id=result["memory_id"],
            )

            # SQL is the source of truth.
            # Ignore missing or inactive records.
            if record is None:
                continue

            memories.append(
                {
                    "memory_id": record.id,
                    "content": record.content,
                    "memory_type": record.memory_type,
                    "source_agent": record.source_agent,
                    "confidence": record.confidence,
                    "similarity": result["similarity"],
                }
            )

        return memories

    def save_memory(
        self,
        session: Session,
        *,
        actor: ActorContext,
        source_agent: str,
        memory_type: str,
        content: str,
        confidence: float = 0.8,
        source_conversation_id: str | None = None,
        source_message_id: str | None = None,
    ) -> dict[str, Any]:
        """Save a memory and its pending vector event in one SQL transaction.

        The caller owns the transaction and must commit or roll back.
        ChromaDB is deliberately not modified in this method.
        """
        settings = get_settings()

        if not settings.memory_enabled:
            raise RuntimeError("Shared memory is disabled.")

        workspace_id, user_id = self._authorize_write(actor)

        dedup_key = build_memory_dedup_key(
            workspace_id,
            user_id,
            memory_type,
            content,
        )

        # Avoid creating a second active record for equivalent content.
        existing = find_active_duplicate(
            session,
            workspace_id=workspace_id,
            user_id=user_id,
            memory_type=memory_type,
            dedup_key=dedup_key,
        )

        if existing is not None:
            return self._memory_result(existing)

        memory_id = str(uuid.uuid4())

        try:
            # The memory and its outbox event must succeed or fail together.
            # The nested transaction also protects the caller's outer
            # transaction when a concurrent insert violates the unique key.
            with session.begin_nested():
                record = create_memory(
                    session,
                    memory_id=memory_id,
                    workspace_id=workspace_id,
                    user_id=user_id,
                    source_agent=source_agent,
                    memory_type=memory_type,
                    content=content,
                    confidence=confidence,
                    source_conversation_id=source_conversation_id,
                    source_message_id=source_message_id,
                    dedup_key=dedup_key,
                )

                create_vector_outbox_event(
                    session,
                    workspace_id=workspace_id,
                    user_id=user_id,
                    memory_id=record.id,
                    operation="upsert",
                )

        except IntegrityError:
            # A concurrent request may have inserted the same memory.
            existing = find_active_duplicate(
                session,
                workspace_id=workspace_id,
                user_id=user_id,
                memory_type=memory_type,
                dedup_key=dedup_key,
            )

            if existing is not None:
                return self._memory_result(existing)

            raise

        return self._memory_result(record)

    def extract_and_save(
        self,
        session: Session,
        *,
        actor: ActorContext,
        source_agent: str,
        conversation_text: str,
        source_conversation_id: str | None = None,
        source_message_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """Extract durable memories and save validated results."""
        settings = get_settings()

        if not settings.memory_enabled or not settings.memory_extraction_enabled:
            return []

        # Authorize before invoking the LLM.
        self._authorize_write(actor)

        extracted = extract_memories(
            conversation_text,
            source_agent=source_agent,
        )

        saved: list[dict[str, Any]] = []

        for item in extracted:
            try:
                result = self.save_memory(
                    session,
                    actor=actor,
                    source_agent=source_agent,
                    memory_type=item["memory_type"],
                    content=item["content"],
                    confidence=item["confidence"],
                    source_conversation_id=source_conversation_id,
                    source_message_id=source_message_id,
                )
                saved.append(result)

            except Exception:
                logger.exception(
                    "Could not persist one extracted memory. "
                    "Continuing with the remaining memories."
                )

        return saved

    def process_pending_vector_events(
        self,
        session: Session,
        *,
        actor: ActorContext,
        limit: int = 50,
    ) -> dict[str, int]:
        """Synchronize this owner's pending SQL outbox events with ChromaDB.

        Call this only after the transaction creating or deactivating memories
        has committed. ChromaDB operations are idempotent, so an event can
        safely be retried if SQL fails after a vector operation.
        """
        settings = get_settings()

        if not settings.memory_enabled:
            return {"processed": 0, "failed": 0}

        workspace_id, user_id = self._authorize_write(actor)

        events = list_pending_vector_outbox(
            session,
            workspace_id=workspace_id,
            user_id=user_id,
            limit=limit,
        )

        # Copy the identifiers before committing individual events.
        event_data = [
            (event.id, event.memory_id, event.operation)
            for event in events
        ]

        processed_count = 0
        failed_count = 0

        for event_id, memory_id, operation in event_data:
            try:
                if operation == "upsert":
                    record = get_memory(
                        session,
                        workspace_id=workspace_id,
                        user_id=user_id,
                        memory_id=memory_id,
                        active_only=True,
                    )

                    if record is not None:
                        self._chroma_store.add_memory(
                            memory_id=record.chroma_id,
                            content=record.content,
                            workspace_id=record.workspace_id,
                            user_id=record.user_id,
                            source_agent=record.source_agent,
                            memory_type=record.memory_type,
                            confidence=record.confidence,
                        )

                        # Recheck SQL after the vector write. Another request may have
                        # deactivated this memory while the ChromaDB upsert was running.
                        latest_record = get_memory(
                            session,
                            workspace_id=workspace_id,
                            user_id=user_id,
                            memory_id=memory_id,
                            active_only=True,
                        )

                        if latest_record is None:
                            self._chroma_store.delete_memory(memory_id)
                    else:
                        # The memory may have been deactivated before
                        # its original upsert event was processed.
                        self._chroma_store.delete_memory(memory_id)

                elif operation == "delete":
                    self._chroma_store.delete_memory(memory_id)

                else:
                    raise ValueError("Unsupported vector outbox operation.")

                marked = mark_vector_outbox_processed(
                    session,
                    workspace_id=workspace_id,
                    user_id=user_id,
                    event_id=event_id,
                )

                if not marked:
                    raise RuntimeError(
                        "Vector outbox event could not be marked processed."
                    )

                # Commit the processed status separately.
                session.commit()
                processed_count += 1

            except Exception as error:
                # Preserve the committed memory and leave its outbox event
                # pending for a later retry.
                session.rollback()

                try:
                    recorded = record_vector_outbox_failure(
                        session,
                        workspace_id=workspace_id,
                        user_id=user_id,
                        event_id=event_id,
                        error=error,
                    )

                    if recorded:
                        session.commit()
                    else:
                        session.rollback()

                except Exception:
                    session.rollback()
                    logger.exception(
                        "Could not record vector outbox failure for event %s.",
                        event_id,
                    )

                failed_count += 1

                logger.warning(
                    "Vector synchronization failed for event %s (%s). "
                    "The event will remain available for retry.",
                    event_id,
                    type(error).__name__,
                )

        return {
            "processed": processed_count,
            "failed": failed_count,
        }

    def list_user_memories(
        self,
        session: Session,
        *,
        actor: ActorContext,
        limit: int = 100,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        """List active memories for the authenticated actor."""
        workspace_id, user_id = self._authorize_read(actor)

        records = list_memories(
            session,
            workspace_id=workspace_id,
            user_id=user_id,
            active_only=True,
            limit=limit,
            offset=offset,
        )

        return [
            {
                "memory_id": record.id,
                "memory_type": record.memory_type,
                "content": record.content,
                "source_agent": record.source_agent,
                "confidence": record.confidence,
                "created_at": record.created_at,
            }
            for record in records
        ]

    def delete_memory(
        self,
        session: Session,
        *,
        actor: ActorContext,
        memory_id: str,
    ) -> bool:
        """Deactivate a memory and enqueue its vector deletion.

        The SQL deactivation and delete event are part of the caller's
        transaction. ChromaDB is changed only after that transaction commits.
        """
        workspace_id, user_id = self._authorize_write(actor)

        with session.begin_nested():
            active_record = get_memory(
                session,
                workspace_id=workspace_id,
                user_id=user_id,
                memory_id=memory_id,
                active_only=True,
            )

            if active_record is None:
                return False

            record = deactivate_memory(
                session,
                workspace_id=workspace_id,
                user_id=user_id,
                memory_id=memory_id,
            )

            if record is None:
                return False

            create_vector_outbox_event(
                session,
                workspace_id=workspace_id,
                user_id=user_id,
                memory_id=record.id,
                operation="delete",
            )

        return True


def get_memory_service() -> MemoryService:
    """Return the shared memory service."""
    return MemoryService()
