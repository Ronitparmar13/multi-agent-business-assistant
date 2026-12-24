
"""Fixed, allowlisted specialist dispatch."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

from app.agents.sales_agent.auth import ActorContext
from app.core.constants import AgentName, MAIN_ROUTER_HANDOFF_TARGET
from app.schemas.agent import AgentRequest, AgentResult
from app.schemas.routing import RoutingDecision

if TYPE_CHECKING:
    from sqlalchemy.orm import Session
    from app.core.config import Settings


async def _run_support(
    request: AgentRequest,
    *,
    communication_preferences: list[str] | None = None,
) -> AgentResult:
    from app.agents.support_agent.adapter import run_agent

    # Preserve the existing one-argument call when no preferences exist.
    if communication_preferences:
        return await run_agent(
            request,
            communication_preferences=communication_preferences,
        )

    return await run_agent(request)


async def _run_sales(request: AgentRequest) -> AgentResult:
    from app.agents.sales_agent.agent import run_agent

    return await run_agent(request)


async def _run_analytics(
    request: AgentRequest,
    **kwargs: Any,
) -> AgentResult:
    from app.agents.analytics_agent.agent import run_agent

    return await run_agent(request, **kwargs)


def _handoff_result(selected_agent: str, reason: str) -> AgentResult:
    return AgentResult(
        answer="",
        selected_agent=selected_agent,
        confidence=0.0,
        handoff_required=True,
        handoff_to=MAIN_ROUTER_HANDOFF_TARGET,
        handoff_reason=reason,
    )


def _get_communication_preferences(
    retrieved_memories: list[dict[str, Any]] | None,
) -> list[str]:
    """Extract only validated communication-preference memory content."""

    if not isinstance(retrieved_memories, list):
        return []

    preferences: list[str] = []

    for memory in retrieved_memories:
        if not isinstance(memory, dict):
            continue

        if memory.get("memory_type") != "communication_preference":
            continue

        content = memory.get("content")

        if isinstance(content, str) and content.strip():
            preferences.append(content.strip()[:500])

    return preferences[:5]


async def dispatch_agent(
    request: AgentRequest,
    decision: RoutingDecision,
    *,
    actor: ActorContext | None = None,
    db: Session | None = None,
    analytics_llm_fn: Any = None,
    settings: Settings | None = None,
    storage_dir: Path | None = None,
    retrieved_memories: list[dict[str, Any]] | None = None,
) -> AgentResult:
    """Dispatch to one explicitly allowed specialist."""

    if decision.selected_agent == AgentName.UNKNOWN:
        return _handoff_result(
            AgentName.UNKNOWN,
            decision.reason or "The request needs clarification.",
        )

    if decision.selected_agent == AgentName.SUPPORT:
        preferences = _get_communication_preferences(retrieved_memories)

        if preferences:
            return await _run_support(
                request,
                communication_preferences=preferences,
            )

        return await _run_support(request)

    if decision.selected_agent == AgentName.SALES:
        # Sales extraction continues to use the current user message only.
        return await _run_sales(request)

    if decision.selected_agent == AgentName.ANALYTICS:
        if actor is None or not actor.trusted or db is None:
            return _handoff_result(
                AgentName.ANALYTICS,
                "Trusted actor and database session are required.",
            )

        if actor.workspace_id.strip() != request.workspace_id.strip():
            return _handoff_result(
                AgentName.ANALYTICS,
                "Authenticated workspace does not match the request.",
            )

        return await _run_analytics(
            request,
            actor=actor,
            db=db,
            llm_fn=analytics_llm_fn,
            settings=settings,
            storage_dir=storage_dir,
        )

    return _handoff_result(
        AgentName.UNKNOWN,
        "Unsupported routing decision.",
    )
