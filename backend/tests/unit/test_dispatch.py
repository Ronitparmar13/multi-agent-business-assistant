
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

def test_dispatch_support_receives_only_communication_preferences(monkeypatch):
    captured = {}

    async def mock_support(request, *, communication_preferences):
        captured["preferences"] = communication_preferences
        return make_result(AgentName.SUPPORT)

    monkeypatch.setattr(dispatch, "_run_support", mock_support)

    memories = [
        {
            "memory_type": "communication_preference",
            "content": "Prefers concise answers.",
        },
        {
            "memory_type": "project_context",
            "content": "Working on an insurance claim project.",
        },
        {
            "memory_type": "goal",
            "content": "Wants to learn more about AI.",
        },
    ]

    result = asyncio.run(
        dispatch.dispatch_agent(
            make_request(),
            make_decision(AgentName.SUPPORT),
            retrieved_memories=memories,
        )
    )

    assert result.selected_agent == AgentName.SUPPORT
    assert captured["preferences"] == [
        "Prefers concise answers."
    ]

def test_dispatch_sales_does_not_pass_retrieved_memories(monkeypatch):
    captured = {}

    async def mock_sales(request):
        captured["request"] = request
        return make_result(AgentName.SALES)

    monkeypatch.setattr(dispatch, "_run_sales", mock_sales)

    result = asyncio.run(
        dispatch.dispatch_agent(
            make_request(),
            make_decision(AgentName.SALES),
            retrieved_memories=[
                {
                    "memory_type": "communication_preference",
                    "content": "Prefers concise answers.",
                }
            ],
        )
    )

    assert result.selected_agent == AgentName.SALES
    assert captured["request"].query == make_request().query


def test_dispatch_analytics_does_not_pass_retrieved_memories(monkeypatch):
    captured = {}

    actor = ActorContext(
        actor_id="test-user",
        workspace_id="test-workspace",
        roles=frozenset({"analytics_read"}),
        trusted=True,
    )

    async def mock_analytics(request, **kwargs):
        captured.update(kwargs)
        return make_result(AgentName.ANALYTICS)

    monkeypatch.setattr(dispatch, "_run_analytics", mock_analytics)

    result = asyncio.run(
        dispatch.dispatch_agent(
            make_request(),
            make_decision(AgentName.ANALYTICS),
            actor=actor,
            db=object(),
            retrieved_memories=[
                {
                    "memory_type": "project_context",
                    "content": "Previously analyzed sales data.",
                }
            ],
        )
    )

    assert result.selected_agent == AgentName.ANALYTICS
    assert captured["actor"] is actor
    assert "retrieved_memories" not in captured
    assert "communication_preferences" not in captured
