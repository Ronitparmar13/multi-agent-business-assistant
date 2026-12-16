from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.core.constants import AgentName, MAIN_ROUTER_HANDOFF_TARGET
from app.schemas import AgentRequest, AgentResult, Citation, RoutingDecision
from app.schemas.agent import MAX_QUERY_LENGTH

ALL_AGENT_NAMES = (
    AgentName.SUPPORT,
    AgentName.SALES,
    AgentName.ANALYTICS,
    AgentName.UNKNOWN,
)


def _valid_request(**overrides) -> AgentRequest:
    payload = {
        "query": "Score this inbound lead",
        "user_id": "user-1",
        "workspace_id": "ws-1",
        "conversation_id": "conv-1",
        "message_id": "msg-1",
    }
    payload.update(overrides)
    return AgentRequest.model_validate(payload)


def test_agent_request_accepts_canonical_fields() -> None:
    request = _valid_request()
    assert request.query == "Score this inbound lead"
    assert request.workspace_id == "ws-1"
    assert request.selected_agent is None
    assert request.metadata == {}


def test_agent_request_strips_and_rejects_blank_query() -> None:
    request = _valid_request(query="  hello  ")
    assert request.query == "hello"

    with pytest.raises(ValidationError):
        _valid_request(query="   ")

    with pytest.raises(ValidationError):
        AgentRequest.model_validate(
            {
                "query": "ok",
                "user_id": "u",
                "workspace_id": "w",
            }
        )


def test_agent_request_rejects_unexpected_fields() -> None:
    with pytest.raises(ValidationError):
        _valid_request(unexpected="value")


def test_agent_request_query_length_limit() -> None:
    assert len(_valid_request(query="a" * MAX_QUERY_LENGTH).query) == MAX_QUERY_LENGTH
    with pytest.raises(ValidationError):
        _valid_request(query="a" * (MAX_QUERY_LENGTH + 1))


def test_citation_and_agent_result_defaults() -> None:
    citation = Citation(source="Company_Profile.pdf", page=2)
    result = AgentResult(
        selected_agent=AgentName.SUPPORT,
        answer="NovaTech is headquartered in Pune.",
        confidence=0.9,
        citations=[citation],
    )
    assert result.handoff_required is False
    assert result.citations[0].page == 2

    with pytest.raises(ValidationError):
        Citation(source="  ")

    with pytest.raises(ValidationError):
        AgentResult(selected_agent="support", confidence=1.5)


def test_agent_result_uses_routing_agent_names() -> None:
    for name in ALL_AGENT_NAMES:
        result = AgentResult(selected_agent=name)
        decision = RoutingDecision(selected_agent=name, confidence=0.5)
        assert result.selected_agent == decision.selected_agent == name

    for invalid in ("billing", "Support", "  support  ", ""):
        with pytest.raises(ValidationError):
            AgentResult(selected_agent=invalid)
        with pytest.raises(ValidationError):
            RoutingDecision(selected_agent=invalid, confidence=0.5)


def test_handoff_result_matches_support_contract() -> None:
    result = AgentResult(
        selected_agent=AgentName.SUPPORT,
        answer="",
        handoff_required=True,
        handoff_to=MAIN_ROUTER_HANDOFF_TARGET,
        handoff_reason="sales",
        confidence=0.8,
    )
    assert result.handoff_to == "main_router"


def test_handoff_required_needs_non_empty_target() -> None:
    with pytest.raises(ValidationError):
        AgentResult(
            selected_agent=AgentName.SUPPORT,
            handoff_required=True,
            handoff_to=None,
        )
    with pytest.raises(ValidationError):
        AgentResult(
            selected_agent=AgentName.SUPPORT,
            handoff_required=True,
            handoff_to="   ",
        )

    result = AgentResult(
        selected_agent=AgentName.SUPPORT,
        handoff_required=True,
        handoff_to="  sales  ",
    )
    assert result.handoff_to == "sales"


def test_no_handoff_allows_missing_target() -> None:
    result = AgentResult(selected_agent=AgentName.SALES, handoff_required=False)
    assert result.handoff_to is None


def test_routing_decision_literals() -> None:
    decision = RoutingDecision(
        selected_agent="sales",
        confidence=0.7,
        reason="lead scoring request",
    )
    assert decision.handoff_required is False

    with pytest.raises(ValidationError):
        RoutingDecision(selected_agent="billing", confidence=0.1)

    with pytest.raises(ValidationError):
        RoutingDecision(selected_agent="support", confidence=-0.01)
