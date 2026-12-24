
"""Authorized shared-memory service for all business assistant agents."""

from __future__ import annotations

import logging
import uuid
from typing import Any

from sqlalchemy.orm import Session

from app.agents.sales_agent.auth import (
    ActorContext,
    READ_ALLOWED_ROLES,
    LEAD_WRITE_ALLOWED_ROLES,
    authorize_actor,
)
from app.core.config import get_settings
from app.services.memory.chroma_store import (
    get_memory_chroma_store,
)
from app.services.memory.extractor import extract_memories
from app.services.memory.repository import (
    create_memory,
    get_memory,
    list_memories,
    deactivate_memory,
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

            # SQL is the source of truth. Ignore missing or inactive records.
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
        """Persist one authorized memory in SQL and ChromaDB.

        The caller owns the SQL transaction and must commit or roll back.
        """
        settings = get_settings()

        if not settings.memory_enabled:
            raise RuntimeError("Shared memory is disabled.")

        workspace_id, user_id = self._authorize_write(actor)

        memory_id = str(uuid.uuid4())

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
        )

        try:
            self._chroma_store.add_memory(
                memory_id=memory_id,
                content=record.content,
                workspace_id=workspace_id,
                user_id=user_id,
                source_agent=record.source_agent,
                memory_type=record.memory_type,
                confidence=record.confidence,
            )
        except Exception:
            # Remove the pending SQL record if vector insertion fails.
            session.delete(record)
            session.flush()
            logger.exception(
                "ChromaDB insertion failed; removed pending SQL memory record."
            )
            raise

        return {
            "memory_id": record.id,
            "memory_type": record.memory_type,
            "content": record.content,
            "confidence": record.confidence,
        }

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
                    "Could not persist one extracted memory."
                    "Continuing with the remaining memories."
                )
                continue

        return saved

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
        """Deactivate a memory in SQL.

        SQL is the source of truth. The vector is retained temporarily
        because the caller owns the SQL transaction. Retrieval ignores
        inactive records, and vector cleanup can happen after commit.
        """
        workspace_id, user_id = self._authorize_write(actor)

        record = deactivate_memory(
            session,
            workspace_id=workspace_id,
            user_id=user_id,
            memory_id=memory_id,
        )

        return record is not None


def get_memory_service() -> MemoryService:
    """Return the shared memory service."""
    return MemoryService()
