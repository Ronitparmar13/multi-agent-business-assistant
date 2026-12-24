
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


async def _run_support(request: AgentRequest) -> AgentResult:
    from app.agents.support_agent.adapter import run_agent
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


async def dispatch_agent(
    request: AgentRequest,
    decision: RoutingDecision,
    *,
    actor: ActorContext | None = None,
    db: Session | None = None,
    analytics_llm_fn: Any = None,
    settings: Settings | None = None,
    storage_dir: Path | None = None,
) -> AgentResult:
    """Dispatch to one explicitly allowed specialist."""

    if decision.selected_agent == AgentName.UNKNOWN:
        return _handoff_result(
            AgentName.UNKNOWN,
            decision.reason or "The request needs clarification.",
        )

    if decision.selected_agent == AgentName.SUPPORT:
        return await _run_support(request)

    if decision.selected_agent == AgentName.SALES:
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
