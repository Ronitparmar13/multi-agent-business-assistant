
import asyncio

from app.orchestrator import dispatch
from app.agents.sales_agent.auth import ActorContext
from app.core.constants import AgentName
from app.schemas.agent import AgentRequest, AgentResult
from app.schemas.routing import RoutingDecision


def make_request():
    return AgentRequest(
        query="Show me business information",
        user_id="test-user",
        workspace_id="test-workspace",
        conversation_id="test-conversation",
    )


def make_decision(agent):
    return RoutingDecision(
        selected_agent=agent,
        confidence=0.95,
        reason="Unit test",
    )


def make_result(agent):
    return AgentResult(
        answer="Mock specialist response",
        selected_agent=agent,
        confidence=0.95,
    )


def test_dispatch_support(monkeypatch):
    async def mock_support(request):
        return make_result(AgentName.SUPPORT)

    monkeypatch.setattr(dispatch, "_run_support", mock_support)

    result = asyncio.run(
        dispatch.dispatch_agent(
            make_request(), make_decision(AgentName.SUPPORT)
        )
    )

    assert result.selected_agent == AgentName.SUPPORT


def test_dispatch_sales(monkeypatch):
    async def mock_sales(request):
        return make_result(AgentName.SALES)

    monkeypatch.setattr(dispatch, "_run_sales", mock_sales)

    result = asyncio.run(
        dispatch.dispatch_agent(
            make_request(), make_decision(AgentName.SALES)
        )
    )

    assert result.selected_agent == AgentName.SALES


def test_dispatch_analytics(monkeypatch):
    actor = ActorContext(
        actor_id="test-user",
        workspace_id="test-workspace",
        roles=frozenset({"analytics_read"}),
        trusted=True,
    )

    async def mock_analytics(request, **kwargs):
        assert kwargs["actor"] is actor
        assert kwargs["db"] is not None
        return make_result(AgentName.ANALYTICS)

    monkeypatch.setattr(dispatch, "_run_analytics", mock_analytics)

    result = asyncio.run(
        dispatch.dispatch_agent(
            make_request(),
            make_decision(AgentName.ANALYTICS),
            actor=actor,
            db=object(),
        )
    )

    assert result.selected_agent == AgentName.ANALYTICS


def test_analytics_without_trusted_dependencies():
    result = asyncio.run(
        dispatch.dispatch_agent(
            make_request(), make_decision(AgentName.ANALYTICS)
        )
    )

    assert result.handoff_required is True
    assert result.handoff_to == "main_router"


def test_dispatch_unknown():
    result = asyncio.run(
        dispatch.dispatch_agent(
            make_request(), make_decision(AgentName.UNKNOWN)
        )
    )

    assert result.selected_agent == AgentName.UNKNOWN
    assert result.handoff_required is True
