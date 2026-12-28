"""Tests for the single-turn LangGraph orchestrator."""

from __future__ import annotations

import asyncio

import pytest

from app.agents.sales_agent.auth import ActorContext
from app.core.constants import AgentName, MAIN_ROUTER_HANDOFF_TARGET
from app.orchestrator import dispatch
from app.orchestrator.orchestrator import run_orchestrator
from app.schemas.agent import AgentRequest, AgentResult
from app.schemas.routing import RoutingDecision


def make_request(metadata: dict | None = None) -> AgentRequest:
    return AgentRequest(
        query="What is the refund policy?",
        user_id="user-001",
        workspace_id="workspace-001",
        conversation_id="conversation-001",
        metadata=metadata or {},
    )


def test_orchestrator_routes_and_dispatches_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = {"route": 0, "dispatch": 0}

    async def fake_route(request: AgentRequest) -> RoutingDecision:
        calls["route"] += 1
        return RoutingDecision(
            selected_agent=AgentName.SUPPORT,
            confidence=0.91,
        )

    async def fake_dispatch(request: AgentRequest, decision: RoutingDecision, **kwargs) -> AgentResult:
        calls["dispatch"] += 1
        assert decision.selected_agent == AgentName.SUPPORT
        return AgentResult(
            answer="You can return eligible items within 30 days.",
            selected_agent=AgentName.SUPPORT,
            confidence=0.91,
        )

    monkeypatch.setattr("app.orchestrator.orchestrator.route_request", fake_route)
    monkeypatch.setattr("app.orchestrator.orchestrator.dispatch_agent", fake_dispatch)

    result = asyncio.run(run_orchestrator(make_request()))

    assert result.selected_agent == AgentName.SUPPORT
    assert result.answer.startswith("You can return")
    assert calls == {"route": 1, "dispatch": 1}


def test_orchestrator_preserves_unknown_handoff(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_route(request: AgentRequest) -> RoutingDecision:
        return RoutingDecision(
            selected_agent=AgentName.UNKNOWN,
            confidence=0.0,
            handoff_required=True,
            reason="Please clarify your request.",
        )

    monkeypatch.setattr("app.orchestrator.orchestrator.route_request", fake_route)

    result = asyncio.run(run_orchestrator(make_request()))

    assert result.handoff_required is True
    assert result.handoff_to == MAIN_ROUTER_HANDOFF_TARGET
    assert result.handoff_reason == "Please clarify your request."
    assert result.metadata["routing"]["confidence"] == 0.0


@pytest.mark.parametrize("agent", [AgentName.SUPPORT, AgentName.SALES, AgentName.ANALYTICS])
def test_orchestrator_blocks_specialist_when_router_requests_handoff(
    monkeypatch: pytest.MonkeyPatch,
    agent: str,
) -> None:
    called = False

    async def fake_route(request: AgentRequest) -> RoutingDecision:
        return RoutingDecision(
            selected_agent=agent,  # type: ignore[arg-type]
            confidence=0.82,
            handoff_required=True,
            reason="Needs human review",
        )

    async def fail_support(request: AgentRequest) -> AgentResult:
        nonlocal called
        called = True
        raise AssertionError("Support must not run")

    async def fail_sales(request: AgentRequest) -> AgentResult:
        nonlocal called
        called = True
        raise AssertionError("Sales must not run")

    async def fail_analytics(request: AgentRequest, **kwargs) -> AgentResult:
        nonlocal called
        called = True
        raise AssertionError("Analytics must not run")

    monkeypatch.setattr("app.orchestrator.orchestrator.route_request", fake_route)
    monkeypatch.setattr(dispatch, "_run_support", fail_support)
    monkeypatch.setattr(dispatch, "_run_sales", fail_sales)
    monkeypatch.setattr(dispatch, "_run_analytics", fail_analytics)

    actor = ActorContext(
        actor_id="user-001",
        workspace_id="workspace-001",
        roles=frozenset({"analytics_read"}),
        trusted=True,
    )
    result = asyncio.run(run_orchestrator(make_request(), actor=actor, db=object()))

    assert called is False
    assert result.selected_agent == agent
    assert result.handoff_required is True
    assert result.handoff_to == MAIN_ROUTER_HANDOFF_TARGET
    assert result.handoff_reason == "Needs human review"
    assert result.confidence == 0.0
    assert result.metadata["routing"]["confidence"] == 0.82


def test_orchestrator_preserves_confidence_contract(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_route(request: AgentRequest) -> RoutingDecision:
        return RoutingDecision(
            selected_agent=AgentName.SUPPORT,
            confidence=0.93,
            handoff_required=False,
            reason="Policy question",
        )

    async def fake_support(request: AgentRequest) -> AgentResult:
        return AgentResult(
            answer="30-day return window.",
            selected_agent=AgentName.SUPPORT,
            confidence=0.0,
        )

    monkeypatch.setattr("app.orchestrator.orchestrator.route_request", fake_route)
    monkeypatch.setattr(dispatch, "_run_support", fake_support)

    result = asyncio.run(run_orchestrator(make_request()))

    assert result.confidence == 0.0
    assert result.metadata["routing"]["confidence"] == 0.93


def test_request_scoped_services_and_dataset_metadata_are_passed_to_dispatch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict = {}

    async def fake_route(request: AgentRequest) -> RoutingDecision:
        assert request.metadata["dataset_id"] == "ds-42"
        return RoutingDecision(
            selected_agent=AgentName.SALES,
            confidence=0.8,
        )

    async def fake_dispatch(request: AgentRequest, decision: RoutingDecision, **kwargs) -> AgentResult:
        captured["metadata"] = dict(request.metadata)
        captured.update(kwargs)
        return AgentResult(
            answer="Lead captured.",
            selected_agent=AgentName.SALES,
        )

    monkeypatch.setattr("app.orchestrator.orchestrator.route_request", fake_route)
    monkeypatch.setattr("app.orchestrator.orchestrator.dispatch_agent", fake_dispatch)

    sentinel_db = object()
    asyncio.run(
        run_orchestrator(
            make_request(metadata={"dataset_id": "ds-42"}),
            db=sentinel_db,
        )
    )

    assert captured["db"] is sentinel_db
    assert captured["metadata"]["dataset_id"] == "ds-42"
