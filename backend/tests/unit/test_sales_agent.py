from __future__ import annotations

import asyncio
import json
import time

import pytest
from langchain_core.messages import AIMessage

from app.agents.sales_agent import agent as sales_agent
from app.agents.sales_agent import extraction as sales_extraction
from app.agents.sales_agent.scoring import COMPLETENESS_RUBRIC_VERSION
from app.schemas.agent import AgentRequest, AgentResult

FULL_QUERY = (
    "Hi, I am Asha Patel from Example Tech. "
    "My email is asha@example.com and my phone is +91 98765 43210. "
    "We are interested in bulk earbuds. "
    "Our budget is 5 lakh rupees. Timeline is this quarter."
)

FULL_CANDIDATES = {
    "contact_name": {"value": "Asha Patel", "evidence": "I am Asha Patel"},
    "contact_email": {"value": "asha@example.com", "evidence": "asha@example.com"},
    "contact_phone": {"value": "+91 98765 43210", "evidence": "+91 98765 43210"},
    "company": {"value": "Example Tech", "evidence": "from Example Tech"},
    "interest": {"value": "bulk earbuds", "evidence": "interested in bulk earbuds"},
    "budget": {"value": "5 lakh rupees", "evidence": "budget is 5 lakh rupees"},
    "timeline": {"value": "this quarter", "evidence": "Timeline is this quarter"},
}


def _request(query: str = FULL_QUERY) -> AgentRequest:
    return AgentRequest(
        query=query,
        user_id="user-1",
        workspace_id="ws-1",
        conversation_id="conv-1",
        message_id="msg-1",
    )


def test_run_agent_returns_structured_sales_metadata(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        sales_extraction,
        "generate_response",
        lambda messages: AIMessage(content=json.dumps(FULL_CANDIDATES)),
    )

    result = asyncio.run(sales_agent.run_agent(_request()))

    assert isinstance(result, AgentResult)
    assert result.selected_agent == "sales"
    assert result.confidence == 0.0
    assert result.citations == []
    assert result.handoff_required is False
    assert result.handoff_to is None
    assert "95/100" in result.answer

    sales = result.metadata["sales"]
    assert sales["extraction_status"] == "success"
    assert sales["unconfirmed"] is True
    assert sales["fields"] == {
        "contact_name": "Asha Patel",
        "contact_email": "asha@example.com",
        "contact_phone": "+91 98765 43210",
        "company": "Example Tech",
        "interest": "bulk earbuds",
        "budget": "5 lakh rupees",
        "timeline": "this quarter",
    }
    assert "source" not in sales["fields"]
    assert sales["evidence"]["contact_name"] == "I am Asha Patel"
    assert sales["rejected_fields"] == {}
    assert sales["errors"] == []
    assert sales["lead_data_completeness_score"] == 95
    assert sales["completeness_breakdown"] == {
        "contact_name": 10,
        "contact_email": 15,
        "contact_phone": 10,
        "company": 10,
        "interest": 20,
        "budget": 15,
        "timeline": 15,
        "source": 0,
    }
    assert sales["rubric_version"] == COMPLETENESS_RUBRIC_VERSION
    assert sales["missing_fields"] == ["source"]
    assert sales["invalid_fields"] == []
    json.dumps(sales)


def test_run_agent_reports_malformed_json_as_failed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        sales_extraction,
        "generate_response",
        lambda messages: AIMessage(content="{not valid json"),
    )

    result = asyncio.run(sales_agent.run_agent(_request()))

    assert result.selected_agent == "sales"
    assert result.answer == "Lead extraction failed."
    sales = result.metadata["sales"]
    assert sales["extraction_status"] == "failed"
    assert sales["unconfirmed"] is True
    assert all(value is None for value in sales["fields"].values())
    assert sales["errors"] == ["Malformed JSON in extraction response."]
    assert sales["lead_data_completeness_score"] == 0
    assert len(sales["missing_fields"]) == 8


def test_run_agent_reports_partial_extraction(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    query = "My name is Asha Patel and my email is not-an-email."
    payload = {
        "contact_name": {"value": "Asha Patel", "evidence": "Asha Patel"},
        "contact_email": {"value": "not-an-email", "evidence": "not-an-email"},
    }
    monkeypatch.setattr(
        sales_extraction,
        "generate_response",
        lambda messages: AIMessage(content=json.dumps(payload)),
    )

    result = asyncio.run(sales_agent.run_agent(_request(query)))

    sales = result.metadata["sales"]
    assert sales["extraction_status"] == "success"
    assert sales["fields"]["contact_name"] == "Asha Patel"
    assert sales["fields"]["contact_email"] is None
    assert sales["rejected_fields"] == {"contact_email": "Invalid email format."}
    assert sales["lead_data_completeness_score"] == 10
    assert sales["missing_fields"] == [
        "contact_email",
        "contact_phone",
        "company",
        "interest",
        "budget",
        "timeline",
        "source",
    ]
    assert sales["invalid_fields"] == []


def test_run_agent_handles_llm_exception(monkeypatch: pytest.MonkeyPatch) -> None:
    def failing_generate_response(messages):
        raise RuntimeError("provider is down")

    monkeypatch.setattr(
        sales_extraction, "generate_response", failing_generate_response
    )

    result = asyncio.run(sales_agent.run_agent(_request()))

    assert result.selected_agent == "sales"
    assert result.answer == "Lead extraction failed."
    sales = result.metadata["sales"]
    assert sales["extraction_status"] == "failed"
    assert sales["errors"] == ["LLM extraction failed: RuntimeError."]
    assert all(value is None for value in sales["fields"].values())
    assert sales["lead_data_completeness_score"] == 0


def test_run_agent_keeps_event_loop_responsive_with_slow_sync_llm(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def slow_generate_response(messages):
        time.sleep(0.2)
        return AIMessage(content=json.dumps(FULL_CANDIDATES))

    monkeypatch.setattr(
        sales_extraction, "generate_response", slow_generate_response
    )

    async def scenario() -> tuple[AgentResult, int]:
        task = asyncio.create_task(sales_agent.run_agent(_request()))
        ticks = 0
        while not task.done():
            await asyncio.sleep(0.01)
            ticks += 1
        return await task, ticks

    result, ticks = asyncio.run(scenario())

    assert result.metadata["sales"]["extraction_status"] == "success"
    assert ticks >= 3


def test_run_agent_does_not_touch_database(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        sales_extraction,
        "generate_response",
        lambda messages: AIMessage(content=json.dumps(FULL_CANDIDATES)),
    )

    # No database engine exists for a write. The agent must still complete.
    result = asyncio.run(sales_agent.run_agent(_request()))

    assert result.metadata["sales"]["extraction_status"] == "success"


def test_run_agent_all_null_extraction_asks_for_lead_details(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    payload = {name: None for name in FULL_CANDIDATES}
    monkeypatch.setattr(
        sales_extraction,
        "generate_response",
        lambda messages: AIMessage(content=json.dumps(payload)),
    )

    result = asyncio.run(sales_agent.run_agent(_request()))

    sales = result.metadata["sales"]
    assert sales["extraction_status"] == "success"
    assert all(value is None for value in sales["fields"].values())
    assert sales["lead_data_completeness_score"] == 0
    assert "No usable lead details were found" in result.answer
    assert "Extracted unconfirmed lead fields" not in result.answer
    assert "share relevant lead information" in result.answer


def test_run_agent_all_fields_rejected_asks_for_lead_details(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    query = "My email is not-an-email."
    payload = {
        "contact_email": {"value": "not-an-email", "evidence": "not-an-email"}
    }
    monkeypatch.setattr(
        sales_extraction,
        "generate_response",
        lambda messages: AIMessage(content=json.dumps(payload)),
    )

    result = asyncio.run(sales_agent.run_agent(_request(query)))

    sales = result.metadata["sales"]
    assert sales["extraction_status"] == "success"
    assert all(value is None for value in sales["fields"].values())
    assert sales["rejected_fields"] == {"contact_email": "Invalid email format."}
    assert sales["lead_data_completeness_score"] == 0
    assert "No usable lead details were found" in result.answer
    assert "Extracted unconfirmed lead fields" not in result.answer
    assert "share relevant lead information" in result.answer


@pytest.mark.parametrize(
    "query, evidence, expected_reason",
    [
        (
            "If I work at Example Tech, I may need a supplier.",
            "I work at Example Tech",
            "Entity assertion is in a conditional or hypothetical statement.",
        ),
        (
            'The example "I work at Example Tech" is hypothetical.',
            "I work at Example Tech",
            "Entity assertion is inside quoted text.",
        ),
        (
            r'The user wrote "She typed \"I work at Example Tech\"."',
            "I work at Example Tech",
            "Entity assertion is inside quoted text.",
        ),
        (
            "I do not think, after many discussions with our team, that "
            "I work at Example Tech.",
            "I work at Example Tech",
            "Entity assertion is negated.",
        ),
        (
            "I work at Example Tech; actually, I do not work there.",
            "I work at Example Tech",
            "Entity assertion is retracted or qualified later in the query.",
        ),
        (
            "I work at Example Tech; not really.",
            "I work at Example Tech",
            "Entity assertion is retracted or qualified later in the query.",
        ),
        (
            "I work at Example Tech; maybe not.",
            "I work at Example Tech",
            "Entity assertion is retracted or qualified later in the query.",
        ),
        (
            "I work at Example Tech; that is not true.",
            "I work at Example Tech",
            "Entity assertion is retracted or qualified later in the query.",
        ),
        (
            "I work at Example Tech, but I do not work there.",
            "I work at Example Tech",
            "Entity assertion is retracted or qualified later in the query.",
        ),
        (
            "I work at Example Tech. Actually, I no longer work there.",
            "I work at Example Tech",
            "Entity assertion is retracted or qualified later in the query.",
        ),
        (
            "I work at Example Tech. That company is not my employer.",
            "I work at Example Tech",
            "Entity assertion is retracted or qualified later in the query.",
        ),
    ],
)
def test_run_agent_rejects_unsafe_company_from_mocked_llm(
    monkeypatch: pytest.MonkeyPatch,
    query: str,
    evidence: str,
    expected_reason: str,
) -> None:
    payload = {
        "company": {"value": "Example Tech", "evidence": evidence},
    }
    monkeypatch.setattr(
        sales_extraction,
        "generate_response",
        lambda messages: AIMessage(content=json.dumps(payload)),
    )

    result = asyncio.run(sales_agent.run_agent(_request(query)))

    sales = result.metadata["sales"]
    assert sales["extraction_status"] == "success"
    assert sales["unconfirmed"] is True
    assert sales["fields"]["company"] is None
    assert sales["rejected_fields"]["company"] == expected_reason
    assert "company" not in sales["evidence"]
    assert sales["lead_data_completeness_score"] == 0
    assert sales["completeness_breakdown"]["company"] == 0
    assert "Example Tech" not in result.answer
    assert "Extracted unconfirmed lead fields" not in result.answer
    assert "No usable lead details were found" in result.answer


@pytest.mark.parametrize(
    "query",
    [
        "I work at Example Tech and I would like a supplier.",
        "I work at Example Tech, but I do not need a supplier.",
        "I work at Example Tech, I would like a supplier.",
        "I work at Example Tech, our URL is example.com/could-you-help.",
        "I work at Example Tech, our URL is example.com/not.",
    ],
)
def test_run_agent_accepts_affirmative_company_with_unrelated_markers(
    monkeypatch: pytest.MonkeyPatch, query: str
) -> None:
    payload = {
        "company": {
            "value": "Example Tech",
            "evidence": "I work at Example Tech",
        }
    }
    monkeypatch.setattr(
        sales_extraction,
        "generate_response",
        lambda messages: AIMessage(content=json.dumps(payload)),
    )

    result = asyncio.run(sales_agent.run_agent(_request(query)))

    sales = result.metadata["sales"]
    assert sales["extraction_status"] == "success"
    assert sales["unconfirmed"] is True
    assert sales["fields"]["company"] == "Example Tech"
    assert sales["evidence"]["company"] == "I work at Example Tech"
    assert sales["rejected_fields"] == {}
    assert sales["lead_data_completeness_score"] == 10
    assert sales["completeness_breakdown"]["company"] == 10
    assert "10/100" in result.answer


@pytest.mark.parametrize(
    "query",
    [
        "If I remember correctly, I work at Example Tech.",
        "Assuming I can, I work at Example Tech.",
        "If I understand correctly, I work at Example Tech.",
        "Unless circumstances change, I work at Example Tech.",
    ],
)
def test_run_agent_rejects_conditional_comma_company_from_mocked_llm(
    monkeypatch: pytest.MonkeyPatch, query: str
) -> None:
    payload = {
        "company": {
            "value": "Example Tech",
            "evidence": "I work at Example Tech",
        }
    }
    monkeypatch.setattr(
        sales_extraction,
        "generate_response",
        lambda messages: AIMessage(content=json.dumps(payload)),
    )

    result = asyncio.run(sales_agent.run_agent(_request(query)))

    sales = result.metadata["sales"]
    assert sales["extraction_status"] == "success"
    assert sales["unconfirmed"] is True
    assert sales["fields"]["company"] is None
    assert sales["rejected_fields"]["company"] == (
        "Entity assertion is in a conditional or hypothetical statement."
    )
    assert "company" not in sales["evidence"]
    assert sales["lead_data_completeness_score"] == 0
    assert sales["completeness_breakdown"]["company"] == 0
    assert "Example Tech" not in result.answer
    assert "Extracted unconfirmed lead fields" not in result.answer
    assert "No usable lead details were found" in result.answer


@pytest.mark.parametrize(
    "query",
    [
        "I work at Example Tech. The product is not really suitable.",
        "I work at Example Tech. Acme is not really a good fit.",
        "I work at Example Tech. My colleague said there is no work today.",
    ],
)
def test_run_agent_accepts_company_with_unrelated_later_statements(
    monkeypatch: pytest.MonkeyPatch, query: str
) -> None:
    payload = {
        "company": {
            "value": "Example Tech",
            "evidence": "I work at Example Tech",
        }
    }
    monkeypatch.setattr(
        sales_extraction,
        "generate_response",
        lambda messages: AIMessage(content=json.dumps(payload)),
    )

    result = asyncio.run(sales_agent.run_agent(_request(query)))

    sales = result.metadata["sales"]
    assert sales["extraction_status"] == "success"
    assert sales["unconfirmed"] is True
    assert sales["fields"]["company"] == "Example Tech"
    assert sales["evidence"]["company"] == "I work at Example Tech"
    assert sales["rejected_fields"] == {}
    assert sales["lead_data_completeness_score"] == 10
    assert sales["completeness_breakdown"]["company"] == 10
    assert "10/100" in result.answer


@pytest.mark.parametrize(
    "query",
    [
        "I work at Example Tech. Acme is not my employer.",
        "I work at Example Tech. My colleague no longer works at Acme.",
    ],
)
def test_run_agent_accepts_company_when_colleague_or_other_company_is_corrected(
    monkeypatch: pytest.MonkeyPatch, query: str
) -> None:
    payload = {
        "company": {
            "value": "Example Tech",
            "evidence": "I work at Example Tech",
        }
    }
    monkeypatch.setattr(
        sales_extraction,
        "generate_response",
        lambda messages: AIMessage(content=json.dumps(payload)),
    )

    result = asyncio.run(sales_agent.run_agent(_request(query)))

    sales = result.metadata["sales"]
    assert sales["extraction_status"] == "success"
    assert sales["fields"]["company"] == "Example Tech"
    assert sales["rejected_fields"] == {}
    assert sales["lead_data_completeness_score"] == 10
    assert sales["completeness_breakdown"]["company"] == 10
    assert "10/100" in result.answer


def test_run_agent_handles_email_false_positive_independently(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    query = "I work at Example Tech and my email is ann.not@example.com."
    payload = {
        "company": {"value": "Example Tech", "evidence": "I work at Example Tech"},
        "contact_email": {
            "value": "ann.not@example.com",
            "evidence": "ann.not@example.com",
        },
    }
    monkeypatch.setattr(
        sales_extraction,
        "generate_response",
        lambda messages: AIMessage(content=json.dumps(payload)),
    )

    result = asyncio.run(sales_agent.run_agent(_request(query)))

    sales = result.metadata["sales"]
    assert sales["extraction_status"] == "success"
    assert sales["fields"]["company"] == "Example Tech"
    assert sales["fields"]["contact_email"] == "ann.not@example.com"
    assert sales["rejected_fields"] == {}
    assert sales["lead_data_completeness_score"] == 25
    assert sales["completeness_breakdown"]["company"] == 10
    assert sales["completeness_breakdown"]["contact_email"] == 15
    assert "25/100" in result.answer
