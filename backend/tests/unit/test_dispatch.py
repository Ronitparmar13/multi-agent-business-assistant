"""Unit tests for allowlisted specialist dispatch and handoff enforcement."""

from __future__ import annotations

import asyncio

import pytest

from app.agents.sales_agent.auth import ActorContext
from app.core.constants import AgentName, MAIN_ROUTER_HANDOFF_TARGET
from app.orchestrator import dispatch
from app.schemas.agent import AgentRequest, AgentResult
from app.schemas.routing import RoutingDecision


def make_request(
    *,
    user_id: str = "test-user",
    workspace_id: str = "test-workspace",
) -> AgentRequest:
    return AgentRequest(
        query="Show me business information",
        user_id=user_id,
        workspace_id=workspace_id,
        conversation_id="test-conversation",
    )


def make_decision(
    agent: str,
    *,
    confidence: float = 0.95,
    handoff_required: bool = False,
    reason: str | None = "Unit test",
) -> RoutingDecision:
    return RoutingDecision(
        selected_agent=agent,  # type: ignore[arg-type]
        confidence=confidence,
        handoff_required=handoff_required,
        reason=reason,
    )


def make_result(agent: str, *, confidence: float = 0.0) -> AgentResult:
    return AgentResult(
        answer="Mock specialist response",
        selected_agent=agent,  # type: ignore[arg-type]
        confidence=confidence,
    )


def make_actor(
    *,
    actor_id: str = "test-user",
    workspace_id: str = "test-workspace",
    trusted: bool = True,
) -> ActorContext:
    return ActorContext(
        actor_id=actor_id,
        workspace_id=workspace_id,
        roles=frozenset({"analytics_read"}),
        trusted=trusted,
    )


def test_dispatch_support_preserves_routing_and_specialist_confidence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def mock_support(request: AgentRequest) -> AgentResult:
        return make_result(AgentName.SUPPORT, confidence=0.0)

    monkeypatch.setattr(dispatch, "_run_support", mock_support)

    decision = make_decision(AgentName.SUPPORT, confidence=0.91, reason="Return policy")
    result = asyncio.run(dispatch.dispatch_agent(make_request(), decision))

    assert result.selected_agent == AgentName.SUPPORT
    assert result.confidence == 0.0
    assert result.metadata["routing"] == {
        "selected_agent": AgentName.SUPPORT,
        "confidence": 0.91,
        "handoff_required": False,
        "reason": "Return policy",
    }


def test_dispatch_sales_does_not_overwrite_specialist_confidence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def mock_sales(request: AgentRequest) -> AgentResult:
        return make_result(AgentName.SALES, confidence=0.83)

    monkeypatch.setattr(dispatch, "_run_sales", mock_sales)

    decision = make_decision(AgentName.SALES, confidence=0.95, reason="Buying inquiry")
    result = asyncio.run(dispatch.dispatch_agent(make_request(), decision))

    assert result.selected_agent == AgentName.SALES
    assert result.confidence == 0.83
    assert result.metadata["routing"]["confidence"] == 0.95


def test_dispatch_analytics(monkeypatch: pytest.MonkeyPatch) -> None:
    actor = make_actor()

    async def mock_analytics(request: AgentRequest, **kwargs) -> AgentResult:
        assert kwargs["actor"] is actor
        assert kwargs["db"] is not None
        return make_result(AgentName.ANALYTICS, confidence=0.94)

    monkeypatch.setattr(dispatch, "_run_analytics", mock_analytics)

    result = asyncio.run(
        dispatch.dispatch_agent(
            make_request(),
            make_decision(AgentName.ANALYTICS, confidence=0.89),
            actor=actor,
            db=object(),
        )
    )

    assert result.selected_agent == AgentName.ANALYTICS
    assert result.confidence == 0.94
    assert result.metadata["routing"]["confidence"] == 0.89


@pytest.mark.parametrize(
    "agent",
    [AgentName.SUPPORT, AgentName.SALES, AgentName.ANALYTICS],
)
def test_handoff_required_blocks_every_known_specialist(
    monkeypatch: pytest.MonkeyPatch,
    agent: str,
) -> None:
    calls = {"support": 0, "sales": 0, "analytics": 0}

    async def fail_support(request: AgentRequest) -> AgentResult:
        calls["support"] += 1
        raise AssertionError("_run_support must not execute when handoff_required=True")

    async def fail_sales(request: AgentRequest) -> AgentResult:
        calls["sales"] += 1
        raise AssertionError("_run_sales must not execute when handoff_required=True")

    async def fail_analytics(request: AgentRequest, **kwargs) -> AgentResult:
        calls["analytics"] += 1
        raise AssertionError("_run_analytics must not execute when handoff_required=True")

    monkeypatch.setattr(dispatch, "_run_support", fail_support)
    monkeypatch.setattr(dispatch, "_run_sales", fail_sales)
    monkeypatch.setattr(dispatch, "_run_analytics", fail_analytics)

    decision = make_decision(
        agent,
        confidence=0.85,
        handoff_required=True,
        reason="Clarification required",
    )
    result = asyncio.run(
        dispatch.dispatch_agent(
            make_request(),
            decision,
            actor=make_actor(),
            db=object(),
        )
    )

    assert calls == {"support": 0, "sales": 0, "analytics": 0}
    assert result.answer == ""
    assert result.selected_agent == agent
    assert result.confidence == 0.0
    assert result.handoff_required is True
    assert result.handoff_to == MAIN_ROUTER_HANDOFF_TARGET
    assert result.handoff_reason == "Clarification required"
    assert result.metadata["routing"] == {
        "selected_agent": agent,
        "confidence": 0.85,
        "handoff_required": True,
        "reason": "Clarification required",
    }


def test_analytics_without_trusted_dependencies(monkeypatch: pytest.MonkeyPatch) -> None:
    called = False

    async def mock_analytics(request: AgentRequest, **kwargs) -> AgentResult:
        nonlocal called
        called = True
        return make_result(AgentName.ANALYTICS)

    monkeypatch.setattr(dispatch, "_run_analytics", mock_analytics)

    result = asyncio.run(
        dispatch.dispatch_agent(make_request(), make_decision(AgentName.ANALYTICS))
    )

    assert called is False
    assert result.selected_agent == AgentName.ANALYTICS
    assert result.handoff_required is True
    assert result.handoff_to == MAIN_ROUTER_HANDOFF_TARGET


def test_analytics_untrusted_actor_blocked(monkeypatch: pytest.MonkeyPatch) -> None:
    called = False

    async def mock_analytics(request: AgentRequest, **kwargs) -> AgentResult:
        nonlocal called
        called = True
        return make_result(AgentName.ANALYTICS)

    monkeypatch.setattr(dispatch, "_run_analytics", mock_analytics)

    result = asyncio.run(
        dispatch.dispatch_agent(
            make_request(),
            make_decision(AgentName.ANALYTICS),
            actor=make_actor(trusted=False),
            db=object(),
        )
    )

    assert called is False
    assert result.handoff_required is True


def test_analytics_mismatched_workspace_blocked(monkeypatch: pytest.MonkeyPatch) -> None:
    called = False

    async def mock_analytics(request: AgentRequest, **kwargs) -> AgentResult:
        nonlocal called
        called = True
        return make_result(AgentName.ANALYTICS)

    monkeypatch.setattr(dispatch, "_run_analytics", mock_analytics)

    result = asyncio.run(
        dispatch.dispatch_agent(
            make_request(workspace_id="workspace-b"),
            make_decision(AgentName.ANALYTICS),
            actor=make_actor(workspace_id="workspace-a"),
            db=object(),
        )
    )

    assert called is False
    assert result.handoff_required is True
    assert "workspace" in (result.handoff_reason or "").lower()


def test_analytics_mismatched_actor_id_blocked(monkeypatch: pytest.MonkeyPatch) -> None:
    called = False

    async def mock_analytics(request: AgentRequest, **kwargs) -> AgentResult:
        nonlocal called
        called = True
        return make_result(AgentName.ANALYTICS)

    monkeypatch.setattr(dispatch, "_run_analytics", mock_analytics)

    result = asyncio.run(
        dispatch.dispatch_agent(
            make_request(user_id="spoofed-user"),
            make_decision(AgentName.ANALYTICS),
            actor=make_actor(actor_id="real-user"),
            db=object(),
        )
    )

    assert called is False
    assert result.handoff_required is True
    assert "actor" in (result.handoff_reason or "").lower()


def test_dispatch_unknown() -> None:
    decision = make_decision(
        AgentName.UNKNOWN,
        confidence=0.2,
        handoff_required=True,
        reason="Please clarify.",
    )
    result = asyncio.run(dispatch.dispatch_agent(make_request(), decision))

    assert result.selected_agent == AgentName.UNKNOWN
    assert result.handoff_required is True
    assert result.handoff_to == MAIN_ROUTER_HANDOFF_TARGET
    assert result.handoff_reason == "Please clarify."
    assert result.metadata["routing"]["confidence"] == 0.2


def test_dispatch_rejects_unallowlisted_agent_decision() -> None:
    bad_decision = RoutingDecision.model_construct(
        selected_agent="shell_exec",
        confidence=0.99,
        handoff_required=False,
        reason="Injected agent",
    )

    result = asyncio.run(dispatch.dispatch_agent(make_request(), bad_decision))

    assert result.selected_agent == AgentName.UNKNOWN
    assert result.handoff_required is True
    assert result.handoff_to == MAIN_ROUTER_HANDOFF_TARGET
    assert result.handoff_reason == "Unsupported routing decision."
