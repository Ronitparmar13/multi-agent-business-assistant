
"""Tests for the single-turn LangGraph orchestrator."""

import asyncio

from app.core.constants import AgentName, MAIN_ROUTER_HANDOFF_TARGET
from app.orchestrator.orchestrator import run_orchestrator
from app.schemas.agent import AgentRequest, AgentResult
from app.schemas.routing import RoutingDecision


def make_request() -> AgentRequest:
    return AgentRequest(
        query="What is the refund policy?",
        user_id="user-001",
        workspace_id="workspace-001",
        conversation_id="conversation-001",
    )


def test_orchestrator_routes_and_dispatches_once(monkeypatch):
    calls = {"route": 0, "dispatch": 0}

    async def fake_route(request):
        calls["route"] += 1

        return RoutingDecision(
            selected_agent=AgentName.SUPPORT,
            confidence=0.91,
        )

    async def fake_dispatch(request, decision, **kwargs):
        calls["dispatch"] += 1

        assert decision.selected_agent == AgentName.SUPPORT

        return AgentResult(
            answer="You can return eligible items within 30 days.",
            selected_agent=AgentName.SUPPORT,
            confidence=0.91,
        )

    monkeypatch.setattr(
        "app.orchestrator.orchestrator.route_request",
        fake_route,
    )
    monkeypatch.setattr(
        "app.orchestrator.orchestrator.dispatch_agent",
        fake_dispatch,
    )

    result = asyncio.run(run_orchestrator(make_request()))

    assert result.selected_agent == AgentName.SUPPORT
    assert result.answer.startswith("You can return")
    assert calls == {"route": 1, "dispatch": 1}


def test_orchestrator_preserves_unknown_handoff(monkeypatch):
    async def fake_route(request):
        return RoutingDecision(
            selected_agent=AgentName.UNKNOWN,
            confidence=0.0,
            handoff_required=True,
            reason="Please clarify your request.",
        )

    async def fake_dispatch(request, decision, **kwargs):
        return AgentResult(
            answer="",
            selected_agent=AgentName.UNKNOWN,
            confidence=0.0,
            handoff_required=True,
            handoff_to=MAIN_ROUTER_HANDOFF_TARGET,
            handoff_reason=decision.reason,
        )

    monkeypatch.setattr(
        "app.orchestrator.orchestrator.route_request",
        fake_route,
    )
    monkeypatch.setattr(
        "app.orchestrator.orchestrator.dispatch_agent",
        fake_dispatch,
    )

    result = asyncio.run(run_orchestrator(make_request()))

    assert result.handoff_required is True
    assert result.handoff_to == MAIN_ROUTER_HANDOFF_TARGET
    assert result.handoff_reason == "Please clarify your request."


def test_request_scoped_services_are_passed_to_dispatch(monkeypatch):
    captured = {}

    async def fake_route(request):
        return RoutingDecision(
            selected_agent=AgentName.SALES,
            confidence=0.8,
        )

    async def fake_dispatch(request, decision, **kwargs):
        captured.update(kwargs)

        return AgentResult(
            answer="Lead captured.",
            selected_agent=AgentName.SALES,
        )

    monkeypatch.setattr(
        "app.orchestrator.orchestrator.route_request",
        fake_route,
    )
    monkeypatch.setattr(
        "app.orchestrator.orchestrator.dispatch_agent",
        fake_dispatch,
    )

    sentinel_db = object()

    asyncio.run(
        run_orchestrator(
            make_request(),
            db=sentinel_db,
        )
    )

    assert captured["db"] is sentinel_db

def test_orchestrator_retrieves_memories_before_dispatch(monkeypatch):
    calls = []
    actor = object()
    db = object()

    expected_memories = [
        {
            "memory_id": "memory-001",
            "content": "The user prefers concise answers.",
            "memory_type": "communication_preference",
            "source_agent": "support",
            "confidence": 0.9,
            "similarity": 0.85,
        }
    ]

    class FakeMemoryService:
        def retrieve_memories(self, session, *, actor, query):
            calls.append("memory")

            assert session is db
            assert actor is actor_context
            assert query == "What is the refund policy?"

            return expected_memories

    actor_context = actor

    async def fake_route(request):
        calls.append("classify")
        return RoutingDecision(
            selected_agent=AgentName.SUPPORT,
            confidence=0.9,
        )

    async def fake_dispatch(request, decision, **kwargs):
        calls.append("dispatch")

        return AgentResult(
            answer="Refund policy retrieved.",
            selected_agent=AgentName.SUPPORT,
            confidence=0.9,
        )

    monkeypatch.setattr(
        "app.orchestrator.orchestrator.route_request",
        fake_route,
    )
    monkeypatch.setattr(
        "app.orchestrator.orchestrator.dispatch_agent",
        fake_dispatch,
    )
    monkeypatch.setattr(
        "app.orchestrator.orchestrator.get_memory_service",
        lambda: FakeMemoryService(),
    )

    result = asyncio.run(
        run_orchestrator(
            make_request(),
            actor=actor,
            db=db,
        )
    )

    assert result.selected_agent == AgentName.SUPPORT
    assert calls == ["classify", "memory", "dispatch"]


def test_orchestrator_skips_memory_without_actor_or_db(monkeypatch):
    dispatch_calls = []

    async def fake_route(request):
        return RoutingDecision(
            selected_agent=AgentName.SUPPORT,
            confidence=0.9,
        )

    async def fake_dispatch(request, decision, **kwargs):
        dispatch_calls.append(True)

        return AgentResult(
            answer="Normal response.",
            selected_agent=AgentName.SUPPORT,
        )

    def unexpected_memory_service():
        raise AssertionError(
            "Memory service should not be initialized without actor and db."
        )

    monkeypatch.setattr(
        "app.orchestrator.orchestrator.route_request",
        fake_route,
    )
    monkeypatch.setattr(
        "app.orchestrator.orchestrator.dispatch_agent",
        fake_dispatch,
    )
    monkeypatch.setattr(
        "app.orchestrator.orchestrator.get_memory_service",
        unexpected_memory_service,
    )

    # Missing actor.
    result_without_actor = asyncio.run(
        run_orchestrator(
            make_request(),
            actor=None,
            db=object(),
        )
    )

    # Missing database session.
    result_without_db = asyncio.run(
        run_orchestrator(
            make_request(),
            actor=object(),
            db=None,
        )
    )

    assert result_without_actor.answer == "Normal response."
    assert result_without_db.answer == "Normal response."
    assert len(dispatch_calls) == 2


def test_orchestrator_continues_when_memory_retrieval_fails(monkeypatch):
    actor = object()
    db = object()
    dispatch_calls = []

    class FailingMemoryService:
        def retrieve_memories(self, session, *, actor, query):
            raise RuntimeError("Simulated memory database failure.")

    async def fake_route(request):
        return RoutingDecision(
            selected_agent=AgentName.SUPPORT,
            confidence=0.9,
        )

    async def fake_dispatch(request, decision, **kwargs):
        dispatch_calls.append(True)

        return AgentResult(
            answer="Response generated without memory.",
            selected_agent=AgentName.SUPPORT,
        )

    monkeypatch.setattr(
        "app.orchestrator.orchestrator.route_request",
        fake_route,
    )
    monkeypatch.setattr(
        "app.orchestrator.orchestrator.dispatch_agent",
        fake_dispatch,
    )
    monkeypatch.setattr(
        "app.orchestrator.orchestrator.get_memory_service",
        lambda: FailingMemoryService(),
    )

    result = asyncio.run(
        run_orchestrator(
            make_request(),
            actor=actor,
            db=db,
        )
    )

    assert result.answer == "Response generated without memory."
    assert dispatch_calls == [True]
