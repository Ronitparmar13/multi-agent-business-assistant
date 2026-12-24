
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
