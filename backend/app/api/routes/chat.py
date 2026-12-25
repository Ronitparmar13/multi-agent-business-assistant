
"""Unified Chat API for the main Router and specialist agents."""

from __future__ import annotations

import logging
import uuid
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.agents.sales_agent.auth import (
    ActorContext,
    LEAD_WRITE_ALLOWED_ROLES,
    READ_ALLOWED_ROLES,
    authorize_actor,
)
from app.api.dependencies import (
    get_analytics_llm_fn,
    get_analytics_storage_dir,
    get_current_actor,
    get_runtime_settings,
)
from app.api.schemas.chat import ChatMessageRequest
from app.core.config import Settings
from app.database.session import get_db
from app.orchestrator.orchestrator import run_orchestrator
from app.schemas.agent import AgentRequest, AgentResult
from app.services.memory.repository import (
    create_conversation_message,
    get_or_create_conversation,
)
from app.services.memory.service import get_memory_service

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/chat", tags=["chat"])


def _persist_chat_history(
    db: Session,
    *,
    actor: ActorContext,
    agent_request: AgentRequest,
    result: AgentResult,
) -> tuple[Any, Any]:
    """Save user and assistant messages within the authenticated scope."""

    authorize_actor(
        actor,
        actor.workspace_id,
        allowed_roles=READ_ALLOWED_ROLES,
        action="conversation.write",
    )

    conversation = get_or_create_conversation(
        db,
        workspace_id=actor.workspace_id,
        user_id=actor.actor_id,
        external_conversation_id=agent_request.conversation_id,
        title=agent_request.query[:255],
    )

    external_message_id = agent_request.message_id or str(uuid.uuid4())

    user_message = create_conversation_message(
        db,
        workspace_id=actor.workspace_id,
        user_id=actor.actor_id,
        conversation_id=conversation.id,
        external_message_id=external_message_id,
        role="user",
        content=agent_request.query,
    )

    create_conversation_message(
        db,
        workspace_id=actor.workspace_id,
        user_id=actor.actor_id,
        conversation_id=conversation.id,
        external_message_id=external_message_id,
        role="assistant",
        content=result.answer,
        source_agent=str(result.selected_agent),
    )

    # Commit history independently of subsequent memory extraction.
    db.commit()

    return conversation, user_message


def _extract_user_memories(
    db: Session,
    *,
    actor: ActorContext,
    settings: Settings,
    agent_request: AgentRequest,
    result: AgentResult,
    conversation: Any,
    user_message: Any,
) -> None:
    """Extract durable memories and retry pending vector synchronization."""

    if not settings.memory_enabled:
        return

    actor_roles = {
        role.strip().lower()
        for role in actor.roles
        if isinstance(role, str)
    }

    if not actor_roles.intersection(LEAD_WRITE_ALLOWED_ROLES):
        logger.info(
            "Skipping memory operations for actor without memory-write permission."
        )
        return

    try:
        memory_service = get_memory_service()
    except Exception:
        logger.exception("Could not initialize the shared memory service.")
        return

    # Memory extraction is optional. Pending vector synchronization
    # must still run when extraction is disabled.
    if settings.memory_extraction_enabled:
        try:
            saved_memories = memory_service.extract_and_save(
                db,
                actor=actor,
                source_agent=str(result.selected_agent),
                conversation_text=f"User: {agent_request.query}",
                source_conversation_id=conversation.id,
                source_message_id=user_message.id,
            )

            if saved_memories:
                db.commit()
                logger.info(
                    "Saved %d durable memories for the authenticated actor.",
                    len(saved_memories),
                )
            else:
                db.rollback()

        except Exception:
            db.rollback()
            logger.exception(
                "Memory extraction or persistence failed. "
                "The chat response and conversation history are preserved."
            )

    # Process pending events after the memory transaction has committed
    # or rolled back. This also retries events from previous requests.
    try:
        sync_result = memory_service.process_pending_vector_events(
            db,
            actor=actor,
        )

        if sync_result["processed"] or sync_result["failed"]:
            logger.info(
                "Memory vector synchronization: %d processed, %d failed.",
                sync_result["processed"],
                sync_result["failed"],
            )

    except Exception:
        db.rollback()
        logger.exception(
            "Could not process pending memory vector events. "
            "The chat response and conversation history are preserved."
        )


@router.post(
    "/messages",
    response_model=AgentResult,
    status_code=status.HTTP_200_OK,
)
async def send_chat_message(
    payload: ChatMessageRequest,
    actor: ActorContext = Depends(get_current_actor),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_runtime_settings),
    analytics_llm_fn: Any = Depends(get_analytics_llm_fn),
    storage_dir: Path | None = Depends(get_analytics_storage_dir),
) -> AgentResult:
    """Authenticate, invoke the orchestrator, and persist conversation history."""

    metadata: dict[str, Any] = {}

    if payload.dataset_id:
        metadata["dataset_id"] = payload.dataset_id

    if payload.sheet_name:
        metadata["sheet_name"] = payload.sheet_name

    agent_request = AgentRequest(
        query=payload.query,
        user_id=actor.actor_id,
        workspace_id=actor.workspace_id,
        conversation_id=payload.conversation_id or str(uuid.uuid4()),
        message_id=payload.message_id or str(uuid.uuid4()),
        metadata=metadata,
    )

    try:
        result = await run_orchestrator(
            agent_request,
            actor=actor,
            db=db,
            analytics_llm_fn=analytics_llm_fn,
            settings=settings,
            storage_dir=storage_dir,
        )
    except Exception:
        logger.exception(
            "Chat orchestration failed for authenticated actor."
        )
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="The assistant is temporarily unavailable. Please try again.",
        ) from None

    # Conversation persistence is independent of memory extraction.
    try:
        conversation, user_message = _persist_chat_history(
            db,
            actor=actor,
            agent_request=agent_request,
            result=result,
        )
    except Exception:
        db.rollback()
        logger.exception(
            "Could not persist conversation history for authenticated actor."
        )
        return result

    # Memory extraction is optional and must not break a successful response.
    _extract_user_memories(
        db,
        actor=actor,
        settings=settings,
        agent_request=agent_request,
        result=result,
        conversation=conversation,
        user_message=user_message,
    )

    return result
