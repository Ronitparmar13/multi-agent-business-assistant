"""Fixed, allowlisted specialist dispatch with strict handoff enforcement."""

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

_ALLOWED_AGENTS = frozenset(
    {
        AgentName.SUPPORT,
        AgentName.SALES,
        AgentName.ANALYTICS,
        AgentName.UNKNOWN,
    }
)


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


def _routing_metadata(decision: RoutingDecision) -> dict[str, Any]:
    return {
        "selected_agent": decision.selected_agent,
        "confidence": decision.confidence,
        "handoff_required": decision.handoff_required,
        "reason": decision.reason,
    }


def _attach_routing_metadata(
    result: AgentResult,
    decision: RoutingDecision,
) -> AgentResult:
    """Preserve router decision metadata without overwriting specialist confidence."""
    metadata = dict(result.metadata)
    metadata["routing"] = _routing_metadata(decision)
    return result.model_copy(update={"metadata": metadata})


def _handoff_result(
    selected_agent: str,
    reason: str,
    *,
    decision: RoutingDecision | None = None,
) -> AgentResult:
    metadata: dict[str, Any] = {}
    if decision is not None:
        metadata["routing"] = _routing_metadata(decision)
    return AgentResult(
        answer="",
        selected_agent=selected_agent,  # type: ignore[arg-type]
        confidence=0.0,
        handoff_required=True,
        handoff_to=MAIN_ROUTER_HANDOFF_TARGET,
        handoff_reason=reason,
        metadata=metadata,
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
    """Dispatch to one explicitly allowed specialist, enforcing handoffs first.

    Confidence contract:
    - ``AgentResult.confidence`` carries the specialist's own reported
      confidence (``0.0`` if a specialist does not report one or on handoff).
    - ``AgentResult.metadata["routing"]["confidence"]`` preserves the original
      ``RoutingDecision.confidence`` from ``route_request()``.
    """
    if decision.selected_agent not in _ALLOWED_AGENTS:
        return _handoff_result(
            AgentName.UNKNOWN,
            "Unsupported routing decision.",
            decision=decision,
        )

    if decision.selected_agent == AgentName.UNKNOWN:
        return _handoff_result(
            AgentName.UNKNOWN,
            decision.reason or "The request needs clarification.",
            decision=decision,
        )

    # Enforce decision.handoff_required BEFORE executing any specialist.
    if decision.handoff_required:
        return _handoff_result(
            decision.selected_agent,
            decision.reason or "The request requires clarification or handoff.",
            decision=decision,
        )

    if decision.selected_agent == AgentName.SUPPORT:
        result = await _run_support(request)
        return _attach_routing_metadata(result, decision)

    if decision.selected_agent == AgentName.SALES:
        result = await _run_sales(request)
        return _attach_routing_metadata(result, decision)

    if decision.selected_agent == AgentName.ANALYTICS:
        if actor is None or not actor.trusted or db is None:
            return _handoff_result(
                AgentName.ANALYTICS,
                "Trusted actor and database session are required.",
                decision=decision,
            )

        if actor.workspace_id.strip() != request.workspace_id.strip():
            return _handoff_result(
                AgentName.ANALYTICS,
                "Authenticated workspace does not match the request.",
                decision=decision,
            )

        if actor.actor_id.strip() != request.user_id.strip():
            return _handoff_result(
                AgentName.ANALYTICS,
                "Authenticated actor does not match the request.",
                decision=decision,
            )

        result = await _run_analytics(
            request,
            actor=actor,
            db=db,
            llm_fn=analytics_llm_fn,
            settings=settings,
            storage_dir=storage_dir,
        )
        return _attach_routing_metadata(result, decision)

    return _handoff_result(
        AgentName.UNKNOWN,
        "Unsupported routing decision.",
        decision=decision,
    )
