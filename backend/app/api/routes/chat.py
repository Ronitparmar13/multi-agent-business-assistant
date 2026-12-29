"""Unified Chat API (JSON + SSE streaming) for the main Router and specialist agents."""

from __future__ import annotations

import json
import logging
import uuid
from collections.abc import AsyncGenerator
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import StreamingResponse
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
from app.api.routes.handoffs import create_handoff_ticket_record
from app.api.schemas.chat import ChatMessageRequest
from app.core.config import Settings
from app.core.constants import (
    AgentName,
    WS_EVENT_AGENT_RESULT,
    WS_EVENT_ERROR,
    WS_EVENT_HANDOFF,
)
from app.database.session import get_db
from app.orchestrator.dispatch import dispatch_agent
from app.orchestrator.orchestrator import run_orchestrator
from app.orchestrator.router import route_request
from app.schemas.agent import AgentRequest, AgentResult

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/chat", tags=["chat"])

_limit_chat = make_rate_limit_checker(
    action="chat_message",
    limit_attr="rate_limit_chat_per_window",
)


def _build_agent_request(payload: ChatMessageRequest, actor: ActorContext) -> AgentRequest:
    metadata: dict[str, Any] = {}
    if payload.dataset_id:
        metadata["dataset_id"] = payload.dataset_id
    if payload.sheet_name:
        metadata["sheet_name"] = payload.sheet_name
    # Identity and workspace come strictly from verified auth principal, never payload.
    return AgentRequest(
        query=payload.query,
        user_id=actor.actor_id,
        workspace_id=actor.workspace_id,
        conversation_id=payload.conversation_id or str(uuid.uuid4()),
        message_id=payload.message_id or str(uuid.uuid4()),
        metadata=metadata,
    )


def _persist_post_run(
    db: Session,
    *,
    result: AgentResult,
    agent_request: AgentRequest,
    request_id: str | None,
) -> None:
    handoff_created = False
    if result.handoff_required:
        try:
            ticket = create_handoff_ticket_record(
                db,
                workspace_id=agent_request.workspace_id,
                conversation_id=agent_request.conversation_id,
                user_id=agent_request.user_id,
                selected_agent=result.selected_agent,
                reason=result.handoff_reason or "Escalated for human review.",
                query=agent_request.query,
            )
            meta = dict(result.metadata)
            meta["handoff_ticket_id"] = ticket.id
            result.metadata = meta
            handoff_created = True
        except SQLAlchemyError:
            db.rollback()
            logger.warning("Handoff ticket insert skipped request_id=%s", request_id or "-")

    # Repositories flush (clearing session.new/dirty/deleted); commit explicitly
    # whenever a handoff ticket or Analytics query row was written.
    if (
        handoff_created
        or db.new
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


def _sse_event(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=True)}\n\n"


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
    agent_request = _build_agent_request(payload, actor)
    try:
        result = await run_orchestrator(
            agent_request,
            actor=actor,
            db=db,
            analytics_llm_fn=analytics_llm_fn,
            settings=settings,
            storage_dir=storage_dir,
        )
        _persist_post_run(
            db, result=result, agent_request=agent_request, request_id=request_id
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


@router.post("/stream", status_code=status.HTTP_200_OK)
async def stream_chat_message(
    payload: ChatMessageRequest,
    actor: ActorContext = Depends(get_current_actor),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_runtime_settings),
    analytics_llm_fn: Any = Depends(get_analytics_llm_fn),
    storage_dir: Path | None = Depends(get_analytics_storage_dir),
    request_id: str | None = Depends(get_request_id),
    _rate_limit: None = Depends(_limit_chat),
) -> StreamingResponse:
    """Stream real routing stages and final AgentResult over Server-Sent Events."""
    agent_request = _build_agent_request(payload, actor)

    async def event_stream() -> AsyncGenerator[str, None]:
        try:
            yield _sse_event(
                "status",
                {"stage": "routing", "message": "Classifying intent with Main Router..."},
            )
            decision = await route_request(agent_request)
            yield _sse_event(
                "status",
                {
                    "stage": "dispatching",
                    "selected_agent": decision.selected_agent,
                    "confidence": decision.confidence,
                    "handoff_required": decision.handoff_required,
                    "message": (
                        "Escalating to human hand-off queue..."
                        if decision.handoff_required or decision.selected_agent == AgentName.UNKNOWN
                        else f"Running {decision.selected_agent} specialist..."
                    ),
                },
            )
            result = await dispatch_agent(
                agent_request,
                decision,
                actor=actor,
                db=db,
                analytics_llm_fn=analytics_llm_fn,
                settings=settings,
                storage_dir=storage_dir,
            )
            _persist_post_run(
                db, result=result, agent_request=agent_request, request_id=request_id
            )
            event_name = (
                WS_EVENT_HANDOFF if result.handoff_required else WS_EVENT_AGENT_RESULT
            )
            yield _sse_event(
                event_name,
                {"result": result.model_dump(mode="json"), "request_id": request_id},
            )
            yield _sse_event("done", {"request_id": request_id})
        except Exception as exc:
            try:
                db.rollback()
            except SQLAlchemyError:
                pass
            logger.warning(
                "Chat stream failed error_type=%s request_id=%s",
                type(exc).__name__,
                request_id or "-",
            )
            yield _sse_event(
                WS_EVENT_ERROR,
                {
                    "detail": "The assistant is temporarily unavailable. Please try again.",
                    "request_id": request_id,
                },
            )

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-store",
            "X-Accel-Buffering": "no",
        },
    )
