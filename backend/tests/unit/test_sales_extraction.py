from __future__ import annotations

import asyncio
import json
import logging

import pytest
from langchain_core.messages import AIMessage
from pydantic import ValidationError

from app.agents.sales_agent import extraction as sales_extraction
from app.agents.sales_agent.schemas import (
    LeadFields,
    is_valid_email_format,
    is_valid_phone_syntax,
    normalize_whitespace,
)
from app.schemas.agent import MAX_QUERY_LENGTH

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


def _content(payload: dict) -> str:
    return json.dumps(payload)


def test_valid_extraction_normalizes_and_marks_unconfirmed() -> None:
    query = (
        "Hi, I am   Asha Patel from Example Tech.   "
        "My email is asha@example.com. "
        "Interested in bulk   earbuds."
    )
    payload = {
        "contact_name": {"value": "  Asha   Patel ", "evidence": "I am   Asha Patel"},
        "contact_email": {"value": "asha@example.com", "evidence": "asha@example.com"},
        "interest": {"value": "bulk earbuds", "evidence": "bulk   earbuds"},
    }

    result = sales_extraction.parse_extraction_content(_content(payload), query)

    assert result.status == "success"
    assert result.unconfirmed is True
    assert result.fields.contact_name == "Asha Patel"
    assert result.fields.contact_email == "asha@example.com"
    assert result.fields.interest == "bulk earbuds"
    assert result.fields.contact_phone is None
    assert result.fields.company is None
    assert result.evidence["contact_name"] == "I am Asha Patel"
    assert result.rejected_fields == {}
    assert result.errors == []
    assert not hasattr(result.fields, "source")


def test_missing_fields_stay_none() -> None:
    query = "Please email me at asha@example.com."
    payload = {
        "contact_name": None,
        "contact_email": {"value": "asha@example.com", "evidence": "asha@example.com"},
        "contact_phone": None,
    }

    result = sales_extraction.parse_extraction_content(_content(payload), query)

    assert result.status == "success"
    assert result.fields.contact_email == "asha@example.com"
    assert result.fields.contact_name is None
    assert result.fields.contact_phone is None
    assert result.rejected_fields == {}


@pytest.mark.parametrize(
    "raw",
    ["", "   ", "{not json", "[]", '"just a string"', "null"],
)
def test_malformed_or_non_object_json_is_rejected(raw: str) -> None:
    result = sales_extraction.parse_extraction_content(raw, FULL_QUERY)

    assert result.status == "failed"
    assert result.fields == LeadFields()
    assert result.errors
    assert result.evidence == {}


def test_unexpected_top_level_keys_are_rejected() -> None:
    payload = {
        **FULL_CANDIDATES,
        "source": "chat",
        "id": "lead-1",
        "lead_score": 99,
    }

    result = sales_extraction.parse_extraction_content(_content(payload), FULL_QUERY)

    assert result.status == "failed"
    assert result.fields == LeadFields()
    assert any("Unexpected extraction properties" in error for error in result.errors)
    assert any("source" in error for error in result.errors)


def test_unexpected_property_inside_field_object_is_rejected() -> None:
    payload = {
        "contact_name": {
            "value": "Asha Patel",
            "evidence": "Asha Patel",
            "score": 10,
        }
    }

    result = sales_extraction.parse_extraction_content(_content(payload), FULL_QUERY)

    assert result.status == "failed"
    assert any("schema violation" in error.lower() for error in result.errors)


def test_schema_type_violation_is_rejected() -> None:
    payload = {"contact_name": "Asha Patel"}

    result = sales_extraction.parse_extraction_content(_content(payload), FULL_QUERY)

    assert result.status == "failed"
    assert any("schema violation" in error.lower() for error in result.errors)


def test_field_length_violations_are_rejected() -> None:
    long_interest = "x" * 2001
    query = f"Interested in {long_interest}"
    payload = {
        "interest": {"value": long_interest, "evidence": f"Interested in {long_interest}"}
    }

    result = sales_extraction.parse_extraction_content(_content(payload), query)

    assert result.status == "failed"
    assert any("schema violation" in error.lower() for error in result.errors)

    long_name = "a" * 256
    query = f"My name is {long_name}"
    payload = {"contact_name": {"value": long_name, "evidence": query}}
    result = sales_extraction.parse_extraction_content(_content(payload), query)
    assert result.status == "failed"


def test_invalid_email_format_rejects_only_that_field() -> None:
    query = "My email is not-an-email and my name is Asha Patel."
    payload = {
        "contact_email": {"value": "not-an-email", "evidence": "not-an-email"},
        "contact_name": {"value": "Asha Patel", "evidence": "Asha Patel"},
    }

    result = sales_extraction.parse_extraction_content(_content(payload), query)

    assert result.status == "success"
    assert result.fields.contact_email is None
    assert result.fields.contact_name == "Asha Patel"
    assert result.rejected_fields["contact_email"] == "Invalid email format."
    assert "contact_email" not in result.evidence


def test_invalid_phone_syntax_rejects_only_that_field() -> None:
    query = "Call me at 12345 or email asha@example.com."
    payload = {
        "contact_phone": {"value": "12345", "evidence": "12345"},
        "contact_email": {"value": "asha@example.com", "evidence": "asha@example.com"},
    }

    result = sales_extraction.parse_extraction_content(_content(payload), query)

    assert result.status == "success"
    assert result.fields.contact_phone is None
    assert result.fields.contact_email == "asha@example.com"
    assert result.rejected_fields["contact_phone"] == "Invalid phone syntax."


def test_phone_with_letters_is_rejected() -> None:
    query = "Call abc1234567"
    payload = {"contact_phone": {"value": "abc1234567", "evidence": "abc1234567"}}

    result = sales_extraction.parse_extraction_content(_content(payload), query)

    assert result.status == "success"
    assert result.fields.contact_phone is None
    assert result.rejected_fields["contact_phone"] == "Invalid phone syntax."


def test_missing_evidence_is_rejected() -> None:
    payload = {"contact_name": {"value": "Asha Patel", "evidence": None}}

    result = sales_extraction.parse_extraction_content(_content(payload), FULL_QUERY)

    assert result.status == "success"
    assert result.fields.contact_name is None
    assert result.rejected_fields["contact_name"] == "Missing evidence for extracted value."


def test_evidence_not_in_query_is_rejected() -> None:
    payload = {
        "contact_name": {
            "value": "Asha Patel",
            "evidence": "I am Asha Patel from the moon",
        }
    }

    result = sales_extraction.parse_extraction_content(_content(payload), FULL_QUERY)

    assert result.status == "success"
    assert result.fields.contact_name is None
    assert (
        result.rejected_fields["contact_name"]
        == "Evidence does not come from the request query."
    )


def test_evidence_in_query_but_not_supporting_value_is_rejected() -> None:
    payload = {
        "contact_name": {
            "value": "Asha Patel",
            "evidence": "from Example Tech",
        }
    }

    result = sales_extraction.parse_extraction_content(_content(payload), FULL_QUERY)

    assert result.status == "success"
    assert result.fields.contact_name is None
    assert (
        result.rejected_fields["contact_name"]
        == "Evidence does not support the extracted value."
    )


def test_invented_value_with_real_quote_is_rejected() -> None:
    payload = {
        "company": {"value": "Moon Corp", "evidence": "from Example Tech"},
    }

    result = sales_extraction.parse_extraction_content(_content(payload), FULL_QUERY)

    assert result.status == "success"
    assert result.fields.company is None
    assert "company" in result.rejected_fields


def test_whitespace_only_value_is_treated_as_missing() -> None:
    payload = {
        "contact_name": {"value": "   ", "evidence": "I am Asha Patel"},
    }

    result = sales_extraction.parse_extraction_content(_content(payload), FULL_QUERY)

    assert result.status == "success"
    assert result.fields.contact_name is None
    assert result.rejected_fields == {}


@pytest.mark.parametrize(
    "email, expected",
    [
        ("asha@example.com", True),
        ("first.last+tag@sub.example.co", True),
        ("user@example", False),
        ("@example.com", False),
        ("asha@.com", False),
        ("a..b@example.com", False),
        ("a b@example.com", False),
        ("asha@example..com", False),
        ("", False),
    ],
)
def test_email_format_validator_is_conservative(email: str, expected: bool) -> None:
    assert is_valid_email_format(email) is expected


@pytest.mark.parametrize(
    "phone, expected",
    [
        ("+91 98765 43210", True),
        ("(020) 1234-5678", True),
        ("1234567", True),
        ("123456789012345", True),
        ("12345", False),
        ("1234567890123456", False),
        ("+91-abc-1234567", False),
        ("++91 98765 43210", False),
        ("91+98765 43210", False),
        ("", False),
    ],
)
def test_phone_syntax_validator(phone: str, expected: bool) -> None:
    assert is_valid_phone_syntax(phone) is expected


def test_normalize_whitespace_and_lead_fields_schema() -> None:
    assert normalize_whitespace("  Asha\t\nPatel  ") == "Asha Patel"

    with pytest.raises(ValidationError):
        LeadFields(contact_name="x" * 256)
    with pytest.raises(ValidationError):
        LeadFields(contact_name="ok", source="chat")


def test_extract_lead_uses_shared_llm(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = []

    def fake_generate_response(messages):
        calls.append(messages)
        return AIMessage(content=_content(FULL_CANDIDATES))

    monkeypatch.setattr(sales_extraction, "generate_response", fake_generate_response)

    result = asyncio.run(sales_extraction.extract_lead(FULL_QUERY))

    assert result.status == "success"
    assert result.fields.contact_name == "Asha Patel"
    assert result.fields.contact_email == "asha@example.com"
    assert len(calls) == 1
    assert calls[0][0]["role"] == "system"
    assert calls[0][1] == {"role": "user", "content": FULL_QUERY}
    assert "source" in calls[0][0]["content"]


def test_extract_lead_maps_llm_exception_to_failed_result(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def failing_generate_response(messages):
        raise RuntimeError("provider is down")

    monkeypatch.setattr(sales_extraction, "generate_response", failing_generate_response)

    result = asyncio.run(sales_extraction.extract_lead(FULL_QUERY))

    assert result.status == "failed"
    assert result.fields == LeadFields()
    assert result.errors == ["LLM extraction failed: RuntimeError."]


def test_extract_lead_handles_empty_llm_content(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        sales_extraction,
        "generate_response",
        lambda messages: AIMessage(content="   "),
    )

    result = asyncio.run(sales_extraction.extract_lead(FULL_QUERY))

    assert result.status == "failed"
    assert result.errors == ["LLM returned empty extraction content."]


def test_name_must_match_complete_tokens() -> None:
    query = "My name is Annette."
    payload = {"contact_name": {"value": "Ann", "evidence": "My name is Annette"}}

    result = sales_extraction.parse_extraction_content(_content(payload), query)

    assert result.status == "success"
    assert result.fields.contact_name is None
    assert result.rejected_fields["contact_name"] == (
        "Evidence does not support the extracted value."
    )


def test_email_must_match_complete_address() -> None:
    query = "Email me at a@example.com."
    payload = {
        "contact_email": {"value": "aa@example.com", "evidence": "a@example.com"}
    }

    result = sales_extraction.parse_extraction_content(_content(payload), query)

    assert result.status == "success"
    assert result.fields.contact_email is None
    assert result.rejected_fields["contact_email"] == (
        "Evidence does not support the extracted value."
    )


def test_phone_must_match_complete_digit_sequence() -> None:
    query = "Call me at +91 98765 43210."
    payload = {
        "contact_phone": {
            "value": "98765 43210",
            "evidence": "+91 98765 43210",
        }
    }

    result = sales_extraction.parse_extraction_content(_content(payload), query)

    assert result.status == "success"
    assert result.fields.contact_phone is None
    assert result.rejected_fields["contact_phone"] == (
        "Evidence does not support the extracted value."
    )


def test_punctuation_differences_in_complete_values_are_accepted() -> None:
    query = "I work at Example-Tech and need bulk earbuds."
    payload = {
        "company": {"value": "Example Tech", "evidence": "work at Example-Tech"},
        "interest": {"value": "bulk earbuds", "evidence": "need bulk earbuds."},
    }

    result = sales_extraction.parse_extraction_content(_content(payload), query)

    assert result.status == "success"
    assert result.fields.company == "Example Tech"
    assert result.fields.interest == "bulk earbuds"
    assert result.rejected_fields == {}


def test_evidence_matching_is_case_insensitive() -> None:
    query = "I am ASHA PATEL and my email is Asha@Example.com."
    payload = {
        "contact_name": {"value": "Asha Patel", "evidence": "I am ASHA PATEL"},
        "contact_email": {
            "value": "asha@example.com",
            "evidence": "Asha@Example.com",
        },
    }

    result = sales_extraction.parse_extraction_content(_content(payload), query)

    assert result.status == "success"
    assert result.fields.contact_name == "Asha Patel"
    assert result.fields.contact_email == "asha@example.com"
    assert result.rejected_fields == {}


@pytest.mark.parametrize("query", ["", "   ", "\n\t"])
def test_extract_lead_rejects_blank_query_without_calling_llm(
    monkeypatch: pytest.MonkeyPatch, query: str
) -> None:
    calls = []

    def fake_generate_response(messages):
        calls.append(messages)
        return AIMessage(content=_content(FULL_CANDIDATES))

    monkeypatch.setattr(sales_extraction, "generate_response", fake_generate_response)

    result = asyncio.run(sales_extraction.extract_lead(query))

    assert result.status == "failed"
    assert result.fields == LeadFields()
    assert result.errors == ["Request query is empty."]
    assert calls == []


@pytest.mark.parametrize(
    "query",
    [
        None,
        123,
        ["My name is Asha Patel."],
        " " * MAX_QUERY_LENGTH,
    ],
    ids=["none", "int", "list", "max-length-whitespace"],
)
def test_extract_lead_rejects_invalid_or_max_blank_query_without_calling_llm(
    monkeypatch: pytest.MonkeyPatch, query: object
) -> None:
    calls = []

    def fake_generate_response(messages):
        calls.append(messages)
        return AIMessage(content=_content(FULL_CANDIDATES))

    monkeypatch.setattr(sales_extraction, "generate_response", fake_generate_response)

    result = asyncio.run(sales_extraction.extract_lead(query))  # type: ignore[arg-type]

    assert result.status == "failed"
    assert result.fields == LeadFields()
    assert result.evidence == {}
    assert result.rejected_fields == {}
    assert result.errors == ["Request query is empty."]
    assert result.unconfirmed is True
    assert calls == []


def test_extract_lead_accepts_exact_max_query_length(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    prefix = "My name is Asha Patel. "
    query = prefix + ("a" * (MAX_QUERY_LENGTH - len(prefix)))
    assert len(query) == MAX_QUERY_LENGTH

    calls = []
    payload = {
        "contact_name": {
            "value": "Asha Patel",
            "evidence": "My name is Asha Patel",
        }
    }

    def fake_generate_response(messages):
        calls.append(messages)
        return AIMessage(content=_content(payload))

    monkeypatch.setattr(sales_extraction, "generate_response", fake_generate_response)

    result = asyncio.run(sales_extraction.extract_lead(query))

    assert result.status == "success"
    assert result.fields.contact_name == "Asha Patel"
    assert result.evidence == {"contact_name": "My name is Asha Patel"}
    assert result.rejected_fields == {}
    assert result.errors == []
    assert result.unconfirmed is True
    assert len(calls) == 1
    assert calls[0][1] == {"role": "user", "content": query}


@pytest.mark.parametrize(
    "query",
    [
        "a" * (MAX_QUERY_LENGTH + 1),
        (" " * 5_000) + "My name is Asha Patel." + (" " * 5_000),
        " " * (MAX_QUERY_LENGTH + 1),
        "x" * 25_000,
    ],
    ids=[
        "over-by-one",
        "whitespace-padded-over-limit",
        "whitespace-only-over-limit",
        "large-oversized",
    ],
)
def test_extract_lead_rejects_oversized_query_without_calling_llm(
    monkeypatch: pytest.MonkeyPatch, query: str
) -> None:
    assert len(query) > MAX_QUERY_LENGTH
    calls = []

    def fail_build_messages(raw_query: str):
        calls.append(("build_extraction_messages", raw_query))
        raise AssertionError("build_extraction_messages must not be called")

    def fail_generate_response(messages):
        calls.append(("generate_response", messages))
        raise AssertionError("generate_response must not be called")

    monkeypatch.setattr(
        sales_extraction, "build_extraction_messages", fail_build_messages
    )
    monkeypatch.setattr(sales_extraction, "generate_response", fail_generate_response)

    result = asyncio.run(sales_extraction.extract_lead(query))

    assert result.status == "failed"
    assert result.fields == LeadFields()
    assert result.evidence == {}
    assert result.rejected_fields == {}
    assert result.errors == [
        f"Request query exceeds maximum length of {MAX_QUERY_LENGTH} characters."
    ]
    assert result.unconfirmed is True
    assert calls == []


def test_extract_lead_logs_only_safe_exception_diagnostics(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    secret = "secret-provider-token-xyz"

    def failing_generate_response(messages):
        raise RuntimeError(f"provider failed with {secret}")

    monkeypatch.setattr(sales_extraction, "generate_response", failing_generate_response)
    # Other tests may run Alembic logging setup, which disables existing loggers.
    monkeypatch.setattr(sales_extraction.logger, "disabled", False)

    with caplog.at_level(logging.WARNING, logger=sales_extraction.__name__):
        result = asyncio.run(sales_extraction.extract_lead(FULL_QUERY))

    assert result.status == "failed"
    assert result.errors == ["LLM extraction failed: RuntimeError."]
    assert secret not in caplog.text
    assert "RuntimeError" in caplog.text


@pytest.mark.parametrize(
    "field_name, value, query",
    [
        ("contact_name", "Ann", "My name is Ann-Marie."),
        ("contact_name", "Ann", "My name is Ann's."),
        ("contact_name", "Marie", "My name is Ann-Marie."),
        ("company", "Tech Solutions", "I work at Example Tech Solutions."),
        ("contact_name", "Ann", "My name is Ann Marie."),
        ("contact_name", "Patel", "I am Asha Patel."),
        ("contact_name", "Asha", "I am Asha Patel."),
        ("company", "Example Tech", "I work at Example Tech Solutions."),
        ("company", "Tech Solutions", "I work at Example Tech Solutions."),
        ("contact_name", "Connor", "My name is O'Connor."),
        ("contact_name", "O'", "My name is O'Connor."),
    ],
)
def test_partial_entity_values_are_rejected(
    field_name: str, value: str, query: str
) -> None:
    payload = {field_name: {"value": value, "evidence": query}}

    result = sales_extraction.parse_extraction_content(_content(payload), query)

    assert result.status == "success"
    assert getattr(result.fields, field_name) is None
    assert result.rejected_fields[field_name] == (
        "Evidence does not support the extracted value."
    )


@pytest.mark.parametrize(
    "field_name, value, query",
    [
        ("contact_name", "Ann-Marie", "My name is Ann-Marie."),
        ("contact_name", "Ann-Marie", "My name is Ann Marie."),
        ("contact_name", "Ann-Marie", "I am ANN-MARIE."),
        ("contact_name", "O'Connor", "My name is O'Connor."),
        ("contact_name", "O'Connor", "My name is O\u2019Connor."),
        ("contact_name", "Ann O'Connor", "My name is Ann O'Connor."),
        ("company", "Example Tech Solutions", "I work at Example Tech Solutions."),
        ("company", "Example Tech", "I work at Example-Tech."),
        ("contact_name", "Asha Patel", "I am Asha Patel."),
    ],
)
def test_complete_entity_values_are_accepted(
    field_name: str, value: str, query: str
) -> None:
    payload = {field_name: {"value": value, "evidence": query}}

    result = sales_extraction.parse_extraction_content(_content(payload), query)

    assert result.status == "success"
    assert getattr(result.fields, field_name) == value
    assert result.rejected_fields == {}


def test_complete_company_with_full_evidence_is_accepted() -> None:
    query = "I work at Example Tech Solutions and need bulk earbuds."
    payload = {
        "company": {
            "value": "Example Tech Solutions",
            "evidence": "I work at Example Tech Solutions",
        }
    }

    result = sales_extraction.parse_extraction_content(_content(payload), query)

    assert result.status == "success"
    assert result.fields.company == "Example Tech Solutions"
    assert result.rejected_fields == {}


def test_entity_value_with_extra_evidence_context_is_accepted() -> None:
    query = "Hi, my name is Ann-Marie and I work at Example Tech."
    payload = {
        "contact_name": {
            "value": "Ann-Marie",
            "evidence": "my name is Ann-Marie",
        },
        "company": {
            "value": "Example Tech",
            "evidence": "I work at Example Tech",
        },
    }

    result = sales_extraction.parse_extraction_content(_content(payload), query)

    assert result.status == "success"
    assert result.fields.contact_name == "Ann-Marie"
    assert result.fields.company == "Example Tech"
    assert result.rejected_fields == {}


def test_entity_value_before_extra_non_context_word_is_rejected() -> None:
    query = "My name is Ann-Marie Solutions."
    payload = {
        "contact_name": {
            "value": "Ann-Marie",
            "evidence": "My name is Ann-Marie Solutions",
        }
    }

    result = sales_extraction.parse_extraction_content(_content(payload), query)

    assert result.status == "success"
    assert result.fields.contact_name is None
    assert result.rejected_fields["contact_name"] == (
        "Evidence does not support the extracted value."
    )


@pytest.mark.parametrize(
    "email, expected",
    [
        ("a" * 64 + "@example.com", True),
        ("a" * 65 + "@example.com", False),
        (
            "a" * 64
            + "@"
            + "b" * 63
            + "."
            + "c" * 63
            + "."
            + "d" * 58
            + ".co",
            True,
        ),
        (
            "a" * 64
            + "@"
            + "b" * 63
            + "."
            + "c" * 63
            + "."
            + "d" * 59
            + ".co",
            False,
        ),
    ],
)
def test_email_length_boundaries(email: str, expected: bool) -> None:
    assert is_valid_email_format(email) is expected


@pytest.mark.parametrize(
    "query, field_name, value, evidence",
    [
        (
            "My name is Ann-Marie.",
            "contact_name",
            "Ann",
            "My name is Ann",
        ),
        (
            "I work at Example Tech Solutions.",
            "company",
            "Tech Solutions",
            "Tech Solutions",
        ),
        (
            "I work at Example Tech Solutions.",
            "company",
            "Example Tech",
            "I work at Example Tech",
        ),
        (
            "I work at Example Tech Company.",
            "company",
            "Example Tech",
            "I work at Example Tech",
        ),
    ],
)
def test_truncated_evidence_cannot_make_partial_entity_valid(
    query: str, field_name: str, value: str, evidence: str
) -> None:
    payload = {field_name: {"value": value, "evidence": evidence}}

    assert evidence.casefold() in query.casefold()
    result = sales_extraction.parse_extraction_content(_content(payload), query)

    assert result.status == "success"
    assert getattr(result.fields, field_name) is None
    assert result.rejected_fields[field_name] == (
        "Evidence does not support the extracted value."
    )


@pytest.mark.parametrize(
    "query, field_name, value, evidence",
    [
        ("My name is Ann-Marie.", "contact_name", "Ann-Marie", "My name is Ann-Marie"),
        ("I am Asha Patel.", "contact_name", "Asha Patel", "I am Asha Patel"),
        (
            "I work at Example Tech Solutions.",
            "company",
            "Example Tech Solutions",
            "I work at Example Tech Solutions",
        ),
        ("Company: Example Tech", "company", "Example Tech", "Company: Example Tech"),
        ("I work for Example-Tech.", "company", "Example Tech", "Example-Tech"),
        ("I am ANN-MARIE.", "contact_name", "Ann-Marie", "ANN-MARIE"),
        (
            "I work at Example Tech Solutions.",
            "company",
            "Example Tech Solutions",
            "Example Tech Solutions",
        ),
    ],
)
def test_query_context_accepts_complete_entity_values(
    query: str, field_name: str, value: str, evidence: str
) -> None:
    payload = {field_name: {"value": value, "evidence": evidence}}

    result = sales_extraction.parse_extraction_content(_content(payload), query)

    assert result.status == "success"
    assert getattr(result.fields, field_name) == value
    assert result.rejected_fields == {}


def test_complete_entity_accepts_shorter_evidence_excerpt() -> None:
    query = "Hi, my name is Ann-Marie and I need bulk earbuds."
    payload = {
        "contact_name": {
            "value": "Ann-Marie",
            "evidence": "My name is Ann-Marie",
        }
    }

    result = sales_extraction.parse_extraction_content(_content(payload), query)

    assert result.status == "success"
    assert result.fields.contact_name == "Ann-Marie"
    assert result.rejected_fields == {}


def test_complete_company_accepts_shorter_evidence_excerpt() -> None:
    query = "Hello, I work at Example Tech Solutions and we need bulk earbuds."
    payload = {
        "company": {
            "value": "Example Tech Solutions",
            "evidence": "Example Tech Solutions",
        }
    }

    result = sales_extraction.parse_extraction_content(_content(payload), query)

    assert result.status == "success"
    assert result.fields.company == "Example Tech Solutions"
    assert result.rejected_fields == {}


@pytest.mark.parametrize(
    "query, field_name, value",
    [
        ("I do not work at Example Tech.", "company", "Example Tech"),
        ("I am not from Example Tech.", "company", "Example Tech"),
        ("We are not affiliated with Example Tech.", "company", "Example Tech"),
        ("My name is not Ann.", "contact_name", "Ann"),
        ("My company is not Example Tech.", "company", "Example Tech"),
        ("Company: not Example Tech", "company", "Example Tech"),
        ("My name is not Ann-Marie.", "contact_name", "Ann-Marie"),
        (
            "I work at Example Tech. I do not work at Example Tech.",
            "company",
            "Example Tech",
        ),
    ],
)
def test_negated_or_contradictory_entity_context_is_rejected(
    query: str, field_name: str, value: str
) -> None:
    payload = {field_name: {"value": value, "evidence": query}}

    result = sales_extraction.parse_extraction_content(_content(payload), query)

    assert result.status == "success"
    assert getattr(result.fields, field_name) is None
    assert result.rejected_fields[field_name] == (
        "Evidence does not support the extracted value."
    )


@pytest.mark.parametrize(
    "field_name, value",
    [
        ("contact_name", "Ann"),
        ("contact_name", "Asha Patel"),
        ("company", "Example Tech"),
    ],
)
def test_entity_evidence_outside_query_is_still_rejected(
    field_name: str, value: str
) -> None:
    query = "My name is Ann-Marie and I work at Example Tech Solutions."
    payload = {
        field_name: {
            "value": value,
            "evidence": "This quote is not in the query",
        }
    }

    result = sales_extraction.parse_extraction_content(_content(payload), query)

    assert result.status == "success"
    assert getattr(result.fields, field_name) is None
    assert result.rejected_fields[field_name] == (
        "Evidence does not come from the request query."
    )


@pytest.mark.parametrize(
    "evidence",
    [
        "If I work at Example Tech, I may need a supplier.",
        "I work at Example Tech",
    ],
)
def test_conditional_company_assertion_is_rejected(evidence: str) -> None:
    query = "If I work at Example Tech, I may need a supplier."
    payload = {"company": {"value": "Example Tech", "evidence": evidence}}

    result = sales_extraction.parse_extraction_content(_content(payload), query)

    assert result.status == "success"
    assert result.fields.company is None
    assert result.rejected_fields["company"] == (
        "Entity assertion is in a conditional or hypothetical statement."
    )


@pytest.mark.parametrize(
    "evidence",
    [
        'The example "I work at Example Tech" is hypothetical.',
        "I work at Example Tech",
    ],
)
def test_quoted_hypothetical_company_assertion_is_rejected(evidence: str) -> None:
    query = 'The example "I work at Example Tech" is hypothetical.'
    payload = {"company": {"value": "Example Tech", "evidence": evidence}}

    result = sales_extraction.parse_extraction_content(_content(payload), query)

    assert result.status == "success"
    assert result.fields.company is None
    assert result.rejected_fields["company"] == (
        "Entity assertion is inside quoted text."
    )


def test_quoted_company_value_is_rejected() -> None:
    query = 'I work at "Example Tech".'
    payload = {
        "company": {
            "value": "Example Tech",
            "evidence": 'I work at "Example Tech"',
        }
    }

    result = sales_extraction.parse_extraction_content(_content(payload), query)

    assert result.status == "success"
    assert result.fields.company is None
    assert result.rejected_fields["company"] == (
        "Entity assertion is inside quoted text."
    )


@pytest.mark.parametrize(
    "field_name, value, query, reason",
    [
        (
            "company",
            "Example Tech",
            "I do not think, after many discussions with our team, that "
            "I work at Example Tech.",
            "Entity assertion is negated.",
        ),
        (
            "company",
            "Example Tech",
            "I do not, after many talks, work at Example Tech.",
            "Evidence does not support the extracted value.",
        ),
        (
            "company",
            "Example Tech",
            "I cannot work at Example Tech.",
            "Evidence does not support the extracted value.",
        ),
        (
            "company",
            "Example Tech",
            "I don't work at Example Tech.",
            "Evidence does not support the extracted value.",
        ),
        (
            "contact_name",
            "Asha Patel",
            "I do not think, after many discussions, that my name is Asha Patel.",
            "Entity assertion is negated.",
        ),
    ],
)
def test_long_distance_negated_entity_assertion_is_rejected(
    field_name: str, value: str, query: str, reason: str
) -> None:
    payload = {field_name: {"value": value, "evidence": query}}

    result = sales_extraction.parse_extraction_content(_content(payload), query)

    assert result.status == "success"
    assert getattr(result.fields, field_name) is None
    assert result.rejected_fields[field_name] == reason


@pytest.mark.parametrize(
    "field_name, value, query",
    [
        ("company", "Example Tech", "I work at Example Tech."),
        ("company", "Example Tech", "My company is Example Tech."),
        ("company", "Example Tech", "Company: Example Tech."),
        ("contact_name", "Asha Patel", "I am Asha Patel."),
        ("contact_name", "Ann-Marie", "My name is Ann-Marie."),
        ("contact_name", "O'Connor", "My name is O'Connor."),
    ],
)
def test_affirmative_sentence_assertions_are_accepted(
    field_name: str, value: str, query: str
) -> None:
    payload = {field_name: {"value": value, "evidence": query}}

    result = sales_extraction.parse_extraction_content(_content(payload), query)

    assert result.status == "success"
    assert getattr(result.fields, field_name) == value
    assert result.rejected_fields == {}


def test_unrelated_negative_sentence_does_not_reject_affirmative_assertion() -> None:
    query = "I do not need a supplier. I work at Example Tech."
    payload = {
        "company": {
            "value": "Example Tech",
            "evidence": "I work at Example Tech",
        }
    }

    result = sales_extraction.parse_extraction_content(_content(payload), query)

    assert result.status == "success"
    assert result.fields.company == "Example Tech"
    assert result.rejected_fields == {}


@pytest.mark.parametrize(
    "query",
    [
        "I work at Example Tech. I do not work at Example Tech.",
        "I do not work at Example Tech. I work at Example Tech.",
    ],
)
def test_conflicting_positive_and_negative_mentions_are_rejected(query: str) -> None:
    payload = {
        "company": {
            "value": "Example Tech",
            "evidence": "I work at Example Tech",
        }
    }

    result = sales_extraction.parse_extraction_content(_content(payload), query)

    assert result.status == "success"
    assert result.fields.company is None
    assert result.rejected_fields["company"] == (
        "Evidence does not support the extracted value."
    )


@pytest.mark.parametrize(
    "query, value, evidence, reason",
    [
        (
            "If I work at Example Tech, I may need a supplier.",
            "Example Tech",
            "I work at Example Tech",
            "Entity assertion is in a conditional or hypothetical statement.",
        ),
        (
            'The example "I work at Example Tech" is hypothetical.',
            "Example Tech",
            "I work at Example Tech",
            "Entity assertion is inside quoted text.",
        ),
        (
            r'The user wrote "She typed \"I work at Example Tech\"."',
            "Example Tech",
            "I work at Example Tech",
            "Entity assertion is inside quoted text.",
        ),
        (
            "I do not think, after many discussions with our team, that "
            "I work at Example Tech.",
            "Example Tech",
            "I work at Example Tech",
            "Entity assertion is negated.",
        ),
        (
            "I work at Example Tech; actually, I do not work there.",
            "Example Tech",
            "I work at Example Tech",
            "Entity assertion is retracted or qualified later in the query.",
        ),
        (
            "I work at Example Tech; not really.",
            "Example Tech",
            "I work at Example Tech",
            "Entity assertion is retracted or qualified later in the query.",
        ),
        (
            "I work at Example Tech; maybe not.",
            "Example Tech",
            "I work at Example Tech",
            "Entity assertion is retracted or qualified later in the query.",
        ),
        (
            "I work at Example Tech; that is not true.",
            "Example Tech",
            "I work at Example Tech",
            "Entity assertion is retracted or qualified later in the query.",
        ),
        (
            "I work at Example Tech, but I do not work there.",
            "Example Tech",
            "I work at Example Tech",
            "Entity assertion is retracted or qualified later in the query.",
        ),
        (
            "I work at Example Tech. Actually, I no longer work there.",
            "Example Tech",
            "I work at Example Tech",
            "Entity assertion is retracted or qualified later in the query.",
        ),
        (
            "I work at Example Tech. That company is not my employer.",
            "Example Tech",
            "I work at Example Tech",
            "Entity assertion is retracted or qualified later in the query.",
        ),
    ],
)
def test_extract_lead_rejects_unsafe_company_from_mocked_llm(
    monkeypatch: pytest.MonkeyPatch,
    query: str,
    value: str,
    evidence: str,
    reason: str,
) -> None:
    payload = {"company": {"value": value, "evidence": evidence}}

    monkeypatch.setattr(
        sales_extraction,
        "generate_response",
        lambda messages: AIMessage(content=_content(payload)),
    )

    result = asyncio.run(sales_extraction.extract_lead(query))

    assert result.status == "success"
    assert result.fields.company is None
    assert result.rejected_fields["company"] == reason
    assert "company" not in result.evidence


@pytest.mark.parametrize(
    "query, evidence",
    [
        (
            r'The user wrote "She typed \"I work at Example Tech\"."',
            "I work at Example Tech",
        ),
        (
            r'The user wrote "She typed \"I work at Example Tech\"."',
            r'She typed \"I work at Example Tech\"',
        ),
        (
            r'The user wrote "She typed \"I work at Example Tech."',
            "I work at Example Tech",
        ),
        (
            r'The user wrote "She typed I work at Example Tech\"."',
            "I work at Example Tech",
        ),
        (
            r'The user wrote "She said \"I work at Example Tech\"."',
            r'\"I work at Example Tech\"',
        ),
        (
            r'The user wrote "She typed \\\"I work at Example Tech\\\"."',
            "I work at Example Tech",
        ),
        (
            'The user wrote “She typed “I work at Example Tech”.”',
            "I work at Example Tech",
        ),
        (
            'The user wrote "She typed \'I work at Example Tech\'."',
            "I work at Example Tech",
        ),
        (
            'The user wrote "I work at Example Tech.',
            "I work at Example Tech",
        ),
        (
            "The user wrote 'I work at Example Tech.",
            "I work at Example Tech",
        ),
        (
            "The user wrote “I work at Example Tech.",
            "I work at Example Tech",
        ),
    ],
)
def test_quoted_assertion_variants_are_rejected(
    query: str, evidence: str
) -> None:
    payload = {
        "company": {"value": "Example Tech", "evidence": evidence},
    }

    result = sales_extraction.parse_extraction_content(_content(payload), query)

    assert result.status == "success"
    assert result.fields.company is None
    assert result.rejected_fields["company"] == (
        "Entity assertion is inside quoted text."
    )


def test_even_backslashes_leave_a_live_closing_quote() -> None:
    query = r'The user wrote "Ends with \\" and I work at Example Tech.'
    payload = {
        "company": {"value": "Example Tech", "evidence": "I work at Example Tech"},
    }

    result = sales_extraction.parse_extraction_content(_content(payload), query)

    assert result.status == "success"
    assert result.fields.company == "Example Tech"
    assert result.rejected_fields == {}


def test_apostrophes_in_names_do_not_open_quote_spans() -> None:
    query = "My name is O'Connor and I work at Example Tech."
    payload = {
        "contact_name": {"value": "O'Connor", "evidence": "My name is O'Connor"},
        "company": {"value": "Example Tech", "evidence": "I work at Example Tech"},
    }

    result = sales_extraction.parse_extraction_content(_content(payload), query)

    assert result.status == "success"
    assert result.fields.contact_name == "O'Connor"
    assert result.fields.company == "Example Tech"
    assert result.rejected_fields == {}


@pytest.mark.parametrize(
    "query",
    [
        "I work at Example Tech and I would like a supplier.",
        "I work at Example Tech, but I do not need a supplier.",
        "I do not need a supplier, but I work at Example Tech.",
        "I work at Example Tech and our site is https://not.example.com/could.",
    ],
)
def test_company_assertion_ignores_unrelated_markers_in_other_clauses(
    query: str,
) -> None:
    payload = {
        "company": {
            "value": "Example Tech",
            "evidence": "I work at Example Tech",
        }
    }

    result = sales_extraction.parse_extraction_content(_content(payload), query)

    assert result.status == "success"
    assert result.fields.company == "Example Tech"
    assert result.rejected_fields == {}


def test_email_with_not_in_local_part_does_not_negate_company() -> None:
    query = "I work at Example Tech and my email is ann.not@example.com."
    payload = {
        "company": {"value": "Example Tech", "evidence": "I work at Example Tech"},
        "contact_email": {
            "value": "ann.not@example.com",
            "evidence": "ann.not@example.com",
        },
    }

    result = sales_extraction.parse_extraction_content(_content(payload), query)

    assert result.status == "success"
    assert result.fields.company == "Example Tech"
    assert result.fields.contact_email == "ann.not@example.com"
    assert result.rejected_fields == {}


@pytest.mark.parametrize(
    "query",
    [
        "I do not think that, after many discussions, I work at Example Tech.",
        "I do not, after many talks, think that I work at Example Tech.",
        "I do not think, after many discussions with our team, that "
        "I work at Example Tech.",
    ],
)
def test_comma_does_not_reset_long_distance_negation(query: str) -> None:
    payload = {
        "company": {
            "value": "Example Tech",
            "evidence": "I work at Example Tech",
        }
    }

    result = sales_extraction.parse_extraction_content(_content(payload), query)

    assert result.status == "success"
    assert result.fields.company is None
    assert result.rejected_fields["company"] == "Entity assertion is negated."


@pytest.mark.parametrize(
    "query",
    [
        "I work at Example Tech and I would like a supplier.",
        "I work at Example Tech, but I do not need a supplier.",
    ],
)
def test_extract_lead_accepts_affirmative_company_with_unrelated_markers(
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
        lambda messages: AIMessage(content=_content(payload)),
    )

    result = asyncio.run(sales_extraction.extract_lead(query))

    assert result.status == "success"
    assert result.fields.company == "Example Tech"
    assert result.rejected_fields == {}


@pytest.mark.parametrize(
    "query",
    [
        "I work at Example Tech, I would like a supplier.",
        "I work at Example Tech, our URL is example.com/could-you-help.",
        "I work at Example Tech, our URL is example.com/not.",
    ],
)
def test_extract_lead_accepts_affirmative_company_comma_clauses(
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
        lambda messages: AIMessage(content=_content(payload)),
    )

    result = asyncio.run(sales_extraction.extract_lead(query))

    assert result.status == "success"
    assert result.fields.company == "Example Tech"
    assert result.evidence["company"] == "I work at Example Tech"
    assert result.rejected_fields == {}


@pytest.mark.parametrize(
    "query, reason",
    [
        (
            "I work at Example Tech; actually, I do not work there.",
            "Entity assertion is retracted or qualified later in the query.",
        ),
        (
            "I work at Example Tech; not really.",
            "Entity assertion is retracted or qualified later in the query.",
        ),
        (
            "I work at Example Tech; maybe not.",
            "Entity assertion is retracted or qualified later in the query.",
        ),
        (
            "I work at Example Tech; that is not true.",
            "Entity assertion is retracted or qualified later in the query.",
        ),
        (
            "I work at Example Tech, but I do not work there.",
            "Entity assertion is retracted or qualified later in the query.",
        ),
    ],
)
def test_postposed_company_corrections_are_rejected(query: str, reason: str) -> None:
    payload = {
        "company": {
            "value": "Example Tech",
            "evidence": "I work at Example Tech",
        }
    }

    result = sales_extraction.parse_extraction_content(_content(payload), query)

    assert result.status == "success"
    assert result.fields.company is None
    assert result.rejected_fields["company"] == reason
    assert "company" not in result.evidence


def test_comma_separated_affirmative_clause_is_accepted() -> None:
    query = "I work at Example Tech, I would like a supplier."
    payload = {
        "company": {"value": "Example Tech", "evidence": "I work at Example Tech"}
    }

    result = sales_extraction.parse_extraction_content(_content(payload), query)

    assert result.status == "success"
    assert result.fields.company == "Example Tech"
    assert result.rejected_fields == {}


@pytest.mark.parametrize(
    "query",
    [
        "I work at Example Tech, our URL is example.com/could-you-help.",
        "I work at Example Tech, our URL is example.com/not.",
    ],
)
def test_bare_domain_urls_do_not_trigger_company_markers(query: str) -> None:
    payload = {
        "company": {"value": "Example Tech", "evidence": "I work at Example Tech"}
    }

    result = sales_extraction.parse_extraction_content(_content(payload), query)

    assert result.status == "success"
    assert result.fields.company == "Example Tech"
    assert result.rejected_fields == {}


@pytest.mark.parametrize(
    "query",
    [
        "If I remember correctly, I work at Example Tech.",
        "Assuming I can, I work at Example Tech.",
        "If I understand correctly, I work at Example Tech.",
        "Unless circumstances change, I work at Example Tech.",
    ],
)
def test_extract_lead_rejects_conditional_comma_company_from_mocked_llm(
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
        lambda messages: AIMessage(content=_content(payload)),
    )

    result = asyncio.run(sales_extraction.extract_lead(query))

    assert result.status == "success"
    assert result.fields.company is None
    assert result.rejected_fields["company"] == (
        "Entity assertion is in a conditional or hypothetical statement."
    )
    assert "company" not in result.evidence


@pytest.mark.parametrize(
    "query",
    [
        "I work at Example Tech. The product is not really suitable.",
        "I work at Example Tech. Acme is not really a good fit.",
        "I work at Example Tech. My colleague said there is no work today.",
    ],
)
def test_extract_lead_accepts_company_with_unrelated_later_statements(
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
        lambda messages: AIMessage(content=_content(payload)),
    )

    result = asyncio.run(sales_extraction.extract_lead(query))

    assert result.status == "success"
    assert result.fields.company == "Example Tech"
    assert result.evidence["company"] == "I work at Example Tech"
    assert result.rejected_fields == {}


@pytest.mark.parametrize(
    "query",
    [
        "I work at Example Tech. Acme is not my employer.",
        "I work at Example Tech. My colleague no longer works at Acme.",
    ],
)
def test_extract_lead_accepts_company_when_colleague_or_other_company_is_corrected(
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
        lambda messages: AIMessage(content=_content(payload)),
    )

    result = asyncio.run(sales_extraction.extract_lead(query))

    assert result.status == "success"
    assert result.fields.company == "Example Tech"
    assert result.rejected_fields == {}


def test_extract_lead_handles_email_false_positive_independently(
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
        lambda messages: AIMessage(content=_content(payload)),
    )

    result = asyncio.run(sales_extraction.extract_lead(query))

    assert result.status == "success"
    assert result.fields.company == "Example Tech"
    assert result.fields.contact_email == "ann.not@example.com"
    assert result.rejected_fields == {}
