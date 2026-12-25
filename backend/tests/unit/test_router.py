
"""Unit tests for the main Router classifier."""

import asyncio
import json
from types import SimpleNamespace

from app.core.constants import AgentName
from app.orchestrator.router import route_request
from app.schemas.agent import AgentRequest


def make_request(query, metadata=None):
    return AgentRequest(
        query=query,
        user_id="user-001",
        workspace_id="workspace-001",
        conversation_id="conversation-001",
        metadata=metadata or {},
    )


def mock_llm_response(selected_agent, confidence=0.95):
    return SimpleNamespace(
        content=json.dumps({
            "selected_agent": selected_agent,
            "confidence": confidence,
            "handoff_required": False,
            "reason": "Test classification",
        })
    )


def test_support_routing(monkeypatch):
    monkeypatch.setattr(
        "app.orchestrator.router.generate_response",
        lambda messages: mock_llm_response(AgentName.SUPPORT),
    )

    result = asyncio.run(
        route_request(make_request("What is your refund policy?"))
    )

    assert result.selected_agent == AgentName.SUPPORT
    assert result.confidence == 0.95


def test_sales_routing(monkeypatch):
    monkeypatch.setattr(
        "app.orchestrator.router.generate_response",
        lambda messages: mock_llm_response(AgentName.SALES),
    )

    result = asyncio.run(
        route_request(make_request("I want to purchase 20 laptops."))
    )

    assert result.selected_agent == AgentName.SALES


def test_analytics_without_dataset_returns_unknown(monkeypatch):
    monkeypatch.setattr(
        "app.orchestrator.router.generate_response",
        lambda messages: mock_llm_response(AgentName.ANALYTICS),
    )

    result = asyncio.run(
        route_request(make_request("Show monthly revenue."))
    )

    assert result.selected_agent == AgentName.UNKNOWN
    assert result.handoff_required is True


def test_analytics_with_dataset(monkeypatch):
    monkeypatch.setattr(
        "app.orchestrator.router.generate_response",
        lambda messages: mock_llm_response(AgentName.ANALYTICS),
    )

    result = asyncio.run(
        route_request(
            make_request(
                "Show monthly revenue.",
                metadata={"dataset_id": "dataset-001"},
            )
        )
    )

    assert result.selected_agent == AgentName.ANALYTICS


def test_unknown_intent(monkeypatch):
    monkeypatch.setattr(
        "app.orchestrator.router.generate_response",
        lambda messages: mock_llm_response(
            AgentName.UNKNOWN, confidence=0.30
        ),
    )

    result = asyncio.run(
        route_request(make_request("Do the thing."))
    )

    assert result.selected_agent == AgentName.UNKNOWN
    assert result.handoff_required is True


def test_invalid_llm_json_returns_safe_unknown(monkeypatch):
    monkeypatch.setattr(
        "app.orchestrator.router.generate_response",
        lambda messages: SimpleNamespace(content="invalid json"),
    )

    result = asyncio.run(
        route_request(make_request("Hello"))
    )

    assert result.selected_agent == AgentName.UNKNOWN
    assert result.handoff_required is True


def test_llm_failure_returns_safe_unknown(monkeypatch):
    def failing_llm(messages):
        raise RuntimeError("Simulated provider failure")

    monkeypatch.setattr(
        "app.orchestrator.router.generate_response",
        failing_llm,
    )

    result = asyncio.run(
        route_request(make_request("Hello"))
    )

    assert result.selected_agent == AgentName.UNKNOWN
    assert result.handoff_required is True
