"""Unified Chat API for the main Router and specialist agents."""

from __future__ import annotations

import logging
import uuid
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.agents.sales_agent.auth import ActorContext
from app.api.dependencies import (
    get_analytics_llm_fn,
    get_analytics_storage_dir,
    get_current_actor,
    get_request_id,
    get_runtime_settings,
    make_rate_limit_checker,
)
from app.api.schemas.chat import ChatMessageRequest
from app.core.config import Settings
from app.core.constants import AgentName
from app.database.session import get_db
from app.orchestrator.orchestrator import run_orchestrator
from app.schemas.agent import AgentRequest, AgentResult

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/chat", tags=["chat"])

_limit_chat = make_rate_limit_checker(
    action="chat_message",
    limit_attr="rate_limit_chat_per_window",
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
    request_id: str | None = Depends(get_request_id),
    _rate_limit: None = Depends(_limit_chat),
) -> AgentResult:
    """Authenticate, construct a trusted request, and invoke the orchestrator."""
    metadata: dict[str, Any] = {}

    if payload.dataset_id:
        metadata["dataset_id"] = payload.dataset_id

    if payload.sheet_name:
        metadata["sheet_name"] = payload.sheet_name

    # Identity and workspace come strictly from verified JWT principal, never payload.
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
        # Analytics repository flushes (does not commit) query/audit rows, clearing
        # session.new/dirty/deleted; commit the open transaction explicitly.
        if (
            db.new
            or db.dirty
            or db.deleted
            or (result.selected_agent == AgentName.ANALYTICS and db.in_transaction())
        ):
            try:
                db.commit()
            except SQLAlchemyError:
                db.rollback()
                logger.warning(
                    "Chat DB commit failed request_id=%s selected_agent=%s",
                    request_id or "-",
                    result.selected_agent,
                )
        return result
    except Exception as exc:
        try:
            db.rollback()
        except SQLAlchemyError:
            pass
        logger.warning(
            "Chat orchestration failed error_type=%s request_id=%s",
            type(exc).__name__,
            request_id or "-",
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="The assistant is temporarily unavailable. Please try again.",
        ) from None
