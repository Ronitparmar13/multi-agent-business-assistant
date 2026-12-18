from __future__ import annotations

import asyncio
import json
from typing import NamedTuple

import pytest
from langchain_core.messages import AIMessage

from app.agents.sales_agent import agent as sales_agent
from app.agents.sales_agent import extraction as sales_extraction
from app.schemas.agent import AgentRequest

CONDITIONAL_REASON = "Entity assertion is in a conditional or hypothetical statement."
POSTPOSED_CORRECTION_REASON = (
    "Entity assertion is retracted or qualified later in the query."
)


class ConditionalCase(NamedTuple):
    query: str
    case_id: str


class EntityCorrectionCase(NamedTuple):
    query: str
    accepted_value: str
    accepted_evidence: str
    rejected_value: str | None
    rejected_evidence: str | None
    rejected_reason: str | None
    case_id: str


CONDITIONAL_CASES = (
    ConditionalCase(
        "In the event I have time, I work at Example Tech.",
        "in-the-event",
    ),
    ConditionalCase(
        "On the assumption that I have time, I work at Example Tech.",
        "on-the-assumption",
    ),
    ConditionalCase(
        "Should circumstances permit, I work at Example Tech.",
        "should-circumstances-permit",
    ),
    ConditionalCase(
        "If circumstances allow; I work at Example Tech.",
        "if-circumstances-allow-semicolon",
    ),
    ConditionalCase(
        "In the event that I have time, I work at Example Tech.",
        "in-the-event-that",
    ),
    ConditionalCase(
        "In the event of sufficient time, I work at Example Tech.",
        "in-the-event-of",
    ),
    ConditionalCase(
        "Presuming I have time, I work at Example Tech.",
        "presuming",
    ),
    ConditionalCase(
        "Provided that circumstances permit, I work at Example Tech.",
        "provided-that",
    ),
    ConditionalCase(
        "Providing that circumstances permit, I work at Example Tech.",
        "providing-that",
    ),
)

ENTITY_CORRECTION_CASES = (
    EntityCorrectionCase(
        "I work at Example Tech. My company is Acme Corp. "
        "That company is not my employer.",
        "Example Tech",
        "I work at Example Tech",
        "Acme Corp",
        "My company is Acme Corp",
        POSTPOSED_CORRECTION_REASON,
        "retracted-other-entity",
    ),
    EntityCorrectionCase(
        "I work at Example Tech. It is not a good time for our team.",
        "Example Tech",
        "I work at Example Tech",
        None,
        None,
        None,
        "unrelated-negation",
    ),
    EntityCorrectionCase(
        "I work at Example Tech. Acme Corp is not my employer.",
        "Example Tech",
        "I work at Example Tech",
        None,
        None,
        None,
        "other-company-negation",
    ),
    EntityCorrectionCase(
        "I work at Johnson and Johnson. My company is Acme Corp. "
        "That company is not my employer.",
        "Johnson and Johnson",
        "I work at Johnson and Johnson",
        "Acme Corp",
        "My company is Acme Corp",
        POSTPOSED_CORRECTION_REASON,
        "johnson-and-johnson-unaffected-acme-retracted",
    ),
)

RETRACTED_ENTITY_CASES = tuple(
    case for case in ENTITY_CORRECTION_CASES if case.rejected_value is not None
)


def _content(payload: dict) -> str:
    return json.dumps(payload)


def _mock_generate_response(monkeypatch: pytest.MonkeyPatch, payload: dict) -> None:
    monkeypatch.setattr(
        sales_extraction,
        "generate_response",
        lambda messages: AIMessage(content=_content(payload)),
    )


def _request(query: str) -> AgentRequest:
    return AgentRequest(
        query=query,
        user_id="user-1",
        workspace_id="ws-1",
        conversation_id="conv-1",
        message_id="msg-1",
    )


def _company_payload(value: str, evidence: str) -> dict:
    return {"company": {"value": value, "evidence": evidence}}


@pytest.mark.parametrize(
    "case",
    CONDITIONAL_CASES,
    ids=[case.case_id for case in CONDITIONAL_CASES],
)
def test_conditional_scope_is_rejected_by_extract_lead(
    monkeypatch: pytest.MonkeyPatch, case: ConditionalCase
) -> None:
    _mock_generate_response(
        monkeypatch,
        _company_payload("Example Tech", "I work at Example Tech"),
    )

    result = asyncio.run(sales_extraction.extract_lead(case.query))

    assert result.status == "success"
    assert result.fields.company is None
    assert result.rejected_fields["company"] == CONDITIONAL_REASON
    assert "company" not in result.evidence


@pytest.mark.parametrize(
    "case",
    CONDITIONAL_CASES,
    ids=[case.case_id for case in CONDITIONAL_CASES],
)
def test_conditional_scope_is_rejected_by_run_agent(
    monkeypatch: pytest.MonkeyPatch, case: ConditionalCase
) -> None:
    _mock_generate_response(
        monkeypatch,
        _company_payload("Example Tech", "I work at Example Tech"),
    )

    result = asyncio.run(sales_agent.run_agent(_request(case.query)))
    sales = result.metadata["sales"]

    assert sales["extraction_status"] == "success"
    assert sales["unconfirmed"] is True
    assert sales["fields"]["company"] is None
    assert sales["rejected_fields"]["company"] == CONDITIONAL_REASON
    assert "company" not in sales["evidence"]
    assert sales["lead_data_completeness_score"] == 0
    assert sales["completeness_breakdown"]["company"] == 0
    assert "Example Tech" not in result.answer
    assert "Extracted unconfirmed lead fields" not in result.answer
    assert "No usable lead details were found" in result.answer


def test_were_it_conditional_inversion_is_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``were it ...`` introduces a hypothetical condition that rejects the lead.

    The assertion uses ``I would work at`` (no direct ``I work at`` context), so
    extraction rejects it without a direct context clause to classify. The Clause
    classifier still marks the sentence conditional.
    """
    query = "Were it possible, I would work at Example Tech."
    _mock_generate_response(
        monkeypatch,
        _company_payload("Example Tech", "I would work at Example Tech"),
    )

    result = asyncio.run(sales_extraction.extract_lead(query))
    assert result.status == "success"
    assert result.fields.company is None
    assert "company" in result.rejected_fields
    assert "company" not in result.evidence

    agent_result = asyncio.run(sales_agent.run_agent(_request(query)))
    sales = agent_result.metadata["sales"]
    assert sales["fields"]["company"] is None
    assert "company" in sales["rejected_fields"]
    assert sales["lead_data_completeness_score"] == 0
    assert sales["completeness_breakdown"]["company"] == 0
    assert "Example Tech" not in agent_result.answer
    assert "No usable lead details were found" in agent_result.answer


@pytest.mark.parametrize(
    "case",
    ENTITY_CORRECTION_CASES,
    ids=[case.case_id for case in ENTITY_CORRECTION_CASES],
)
def test_entity_correction_keeps_unaffected_entity_accepted(
    monkeypatch: pytest.MonkeyPatch, case: EntityCorrectionCase
) -> None:
    _mock_generate_response(
        monkeypatch,
        _company_payload(case.accepted_value, case.accepted_evidence),
    )

    result = asyncio.run(sales_extraction.extract_lead(case.query))

    assert result.status == "success"
    assert result.fields.company == case.accepted_value
    assert result.rejected_fields == {}
    assert result.evidence["company"] == case.accepted_evidence


@pytest.mark.parametrize(
    "case",
    RETRACTED_ENTITY_CASES,
    ids=[case.case_id for case in RETRACTED_ENTITY_CASES],
)
def test_entity_correction_rejects_retracted_entity(
    monkeypatch: pytest.MonkeyPatch, case: EntityCorrectionCase
) -> None:
    assert case.rejected_value is not None
    assert case.rejected_evidence is not None
    _mock_generate_response(
        monkeypatch,
        _company_payload(case.rejected_value, case.rejected_evidence),
    )

    result = asyncio.run(sales_extraction.extract_lead(case.query))

    assert result.status == "success"
    assert result.fields.company is None
    assert result.rejected_fields["company"] == case.rejected_reason
    assert "company" not in result.evidence


@pytest.mark.parametrize(
    "case",
    ENTITY_CORRECTION_CASES,
    ids=[case.case_id for case in ENTITY_CORRECTION_CASES],
)
def test_entity_correction_keeps_unaffected_entity_scored_in_run_agent(
    monkeypatch: pytest.MonkeyPatch, case: EntityCorrectionCase
) -> None:
    _mock_generate_response(
        monkeypatch,
        _company_payload(case.accepted_value, case.accepted_evidence),
    )

    result = asyncio.run(sales_agent.run_agent(_request(case.query)))
    sales = result.metadata["sales"]

    assert sales["extraction_status"] == "success"
    assert sales["unconfirmed"] is True
    assert sales["fields"]["company"] == case.accepted_value
    assert sales["rejected_fields"] == {}
    assert sales["lead_data_completeness_score"] == 10
    assert sales["completeness_breakdown"]["company"] == 10
    assert "10/100" in result.answer


@pytest.mark.parametrize(
    "case",
    RETRACTED_ENTITY_CASES,
    ids=[case.case_id for case in RETRACTED_ENTITY_CASES],
)
def test_entity_correction_rejected_entity_scores_zero_in_run_agent(
    monkeypatch: pytest.MonkeyPatch, case: EntityCorrectionCase
) -> None:
    assert case.rejected_value is not None
    assert case.rejected_evidence is not None
    _mock_generate_response(
        monkeypatch,
        _company_payload(case.rejected_value, case.rejected_evidence),
    )

    result = asyncio.run(sales_agent.run_agent(_request(case.query)))
    sales = result.metadata["sales"]

    assert sales["extraction_status"] == "success"
    assert sales["unconfirmed"] is True
    assert sales["fields"]["company"] is None
    assert sales["rejected_fields"]["company"] == case.rejected_reason
    assert "company" not in sales["evidence"]
    assert sales["lead_data_completeness_score"] == 0
    assert sales["completeness_breakdown"]["company"] == 0
    assert case.rejected_value not in result.answer
    assert "Extracted unconfirmed lead fields" not in result.answer
    assert "No usable lead details were found" in result.answer


def _registry_for(query: str):
    spans = sales_extraction._sentence_spans(query)
    clause_cache = {}
    for sentence_index in range(len(spans)):
        spans_for = clause_cache.get(sentence_index)
        if spans_for is None:
            spans_for = sales_extraction._clause_spans_for_sentence(
                query, spans[sentence_index]
            )
            clause_cache[sentence_index] = spans_for
    return sales_extraction._build_entity_occurrence_registry(
        "company",
        query,
        sales_extraction._tokens_with_spans(query),
        spans,
        clause_cache,
    )


class TestEntityOccurrenceRegistry:
    def test_johnson_and_johnson_registered_complete(self) -> None:
        query = "I work at Johnson and Johnson."
        occurrences = _registry_for(query)
        assert len(occurrences) == 1
        occ = occurrences[0]
        assert occ.value == "Johnson and Johnson"
        assert occ.start == 10
        assert occ.end == 29
        assert occ.sentence_index == 0
        assert occ.clause_index == 0
        assert query[occ.start : occ.end] == "Johnson and Johnson"

    def test_research_and_development_inc_registered_complete(self) -> None:
        query = "I work at Research and Development Inc."
        occurrences = _registry_for(query)
        assert len(occurrences) == 1
        occ = occurrences[0]
        assert occ.value == "Research and Development Inc"
        assert occ.start == 10
        assert occ.end == 38
        assert query[occ.start : occ.end] == "Research and Development Inc"

    def test_and_does_not_truncate_company_name(self) -> None:
        query = "I work at Johnson and Johnson and I need a supplier."
        occurrences = _registry_for(query)
        assert len(occurrences) == 1
        assert occurrences[0].value == "Johnson and Johnson"
        assert occurrences[0].start == 10
        assert occurrences[0].end == 29

    def test_and_followed_by_independent_clause_terminates_name(self) -> None:
        query = "I work at Johnson and Johnson, and I would like a supplier."
        occurrences = _registry_for(query)
        assert len(occurrences) == 1
        assert occurrences[0].value == "Johnson and Johnson"
        assert occurrences[0].end == 29

    def test_multiple_companies_independent_entries(self) -> None:
        query = "I work at Johnson and Johnson. My company is Acme Corp."
        occurrences = _registry_for(query)
        values = [(o.value, o.start, o.end) for o in occurrences]
        assert ("Johnson and Johnson", 10, 29) in values
        assert ("Acme Corp", 45, 54) in values
        assert len(occurrences) == 2

    def test_partial_entity_not_registered_as_complete(self) -> None:
        query = "I work at Johnson and Johnson."
        occurrences = _registry_for(query)
        values = [occ.value for occ in occurrences]
        assert "Johnson and Johnson" in values
        assert "Johnson" not in values


def test_research_and_development_inc_correction_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Case B: ``Research and Development Inc.`` retracted via ``that company``."""
    query = "I work at Research and Development Inc. That company is not my employer."
    _mock_generate_response(
        monkeypatch,
        _company_payload("Research and Development Inc", "I work at Research and Development Inc"),
    )

    result = asyncio.run(sales_extraction.extract_lead(query))
    assert result.status == "success"
    assert result.fields.company is None
    assert result.rejected_fields["company"] == POSTPOSED_CORRECTION_REASON
    assert "company" not in result.evidence

    agent_result = asyncio.run(sales_agent.run_agent(_request(query)))
    sales = agent_result.metadata["sales"]
    assert sales["fields"]["company"] is None
    assert sales["rejected_fields"]["company"] == POSTPOSED_CORRECTION_REASON
    assert sales["lead_data_completeness_score"] == 0
    assert sales["completeness_breakdown"]["company"] == 0
    assert "Research and Development Inc" not in agent_result.answer
    assert "No usable lead details were found" in agent_result.answer


@pytest.mark.parametrize(
    "query,value,evidence",
    [
        ("I work at Johnson and Johnson.", "Johnson and Johnson", "I work at Johnson and Johnson"),
        ("I work at Research and Development Inc.", "Research and Development Inc", "I work at Research and Development Inc"),
    ],
)
def test_complete_company_with_conjunction_is_accepted(
    monkeypatch: pytest.MonkeyPatch, query: str, value: str, evidence: str
) -> None:
    """Case C: complete company names with ``and`` are accepted."""
    _mock_generate_response(
        monkeypatch,
        _company_payload(value, evidence),
    )

    result = asyncio.run(sales_extraction.extract_lead(query))
    assert result.status == "success"
    assert result.fields.company == value
    assert result.rejected_fields == {}
    assert result.evidence["company"] == evidence


def test_company_with_and_followed_by_supplier_clause_is_accepted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Case D: company name ends before an independent ``and`` clause."""
    query = "I work at Johnson and Johnson, and I would like a supplier."
    _mock_generate_response(
        monkeypatch,
        _company_payload("Johnson and Johnson", "I work at Johnson and Johnson"),
    )

    result = asyncio.run(sales_extraction.extract_lead(query))
    assert result.status == "success"
    assert result.fields.company == "Johnson and Johnson"
    assert result.rejected_fields == {}

    agent_result = asyncio.run(sales_agent.run_agent(_request(query)))
    sales = agent_result.metadata["sales"]
    assert sales["fields"]["company"] == "Johnson and Johnson"
    assert sales["lead_data_completeness_score"] == 10
    assert sales["completeness_breakdown"]["company"] == 10


def test_company_with_and_and_supplier_clause_no_comma_is_accepted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Case D variant: no comma before the independent ``and`` clause."""
    query = "I work at Johnson and Johnson and I need a supplier."
    _mock_generate_response(
        monkeypatch,
        _company_payload("Johnson and Johnson", "I work at Johnson and Johnson"),
    )

    result = asyncio.run(sales_extraction.extract_lead(query))
    assert result.status == "success"
    assert result.fields.company == "Johnson and Johnson"
    assert result.rejected_fields == {}


def test_multiple_companies_resolved_independently(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Case E: each company mention is registered and corrected independently."""
    query = "I work at Johnson and Johnson. My company is Acme Corp. That company is not my employer."
    occurrences = _registry_for(query)
    values = [(occ.value, occ.start, occ.end) for occ in occurrences]
    assert ("Johnson and Johnson", 10, 29) in values
    assert ("Acme Corp", 45, 54) in values
    assert len(occurrences) == 2

    # Johnson and Johnson proposed -> accepted (that company refers to Acme Corp).
    _mock_generate_response(
        monkeypatch,
        _company_payload("Johnson and Johnson", "I work at Johnson and Johnson"),
    )
    result = asyncio.run(sales_extraction.extract_lead(query))
    assert result.fields.company == "Johnson and Johnson"
    assert result.rejected_fields == {}

    # Acme Corp proposed -> rejected (that company refers to Acme Corp).
    _mock_generate_response(
        monkeypatch,
        _company_payload("Acme Corp", "My company is Acme Corp"),
    )
    result = asyncio.run(sales_extraction.extract_lead(query))
    assert result.fields.company is None
    assert result.rejected_fields["company"] == POSTPOSED_CORRECTION_REASON


def test_partial_company_value_is_not_accepted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Case F: a substring of a complete company occurrence is rejected."""
    query = "I work at Johnson and Johnson."
    _mock_generate_response(
        monkeypatch,
        _company_payload("Johnson", "Johnson"),
    )

    result = asyncio.run(sales_extraction.extract_lead(query))
    assert result.status == "success"
    assert result.fields.company is None
    assert "company" in result.rejected_fields
    assert "company" not in result.evidence


# --- New regression tests for ampersand normalization and coordinated companies ---


def test_ampersand_company_correction_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Ampersand company corrected via 'that company is not my employer'."""
    query = "I work at Johnson & Johnson. That company is not my employer."
    _mock_generate_response(
        monkeypatch,
        _company_payload("Johnson & Johnson", "I work at Johnson & Johnson"),
    )

    result = asyncio.run(sales_extraction.extract_lead(query))
    assert result.status == "success"
    assert result.fields.company is None
    assert result.rejected_fields["company"] == POSTPOSED_CORRECTION_REASON
    assert "company" not in result.evidence

    agent_result = asyncio.run(sales_agent.run_agent(_request(query)))
    sales = agent_result.metadata["sales"]
    assert sales["fields"]["company"] is None
    assert sales["rejected_fields"]["company"] == POSTPOSED_CORRECTION_REASON
    assert sales["lead_data_completeness_score"] == 0
    assert sales["completeness_breakdown"]["company"] == 0
    assert "Johnson & Johnson" not in agent_result.answer
    assert "No usable lead details were found" in agent_result.answer


def test_ampersand_company_affirmative_accepted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Ampersand company accepted when stated affirmatively."""
    query = "I work at Johnson & Johnson."
    _mock_generate_response(
        monkeypatch,
        _company_payload("Johnson & Johnson", "I work at Johnson & Johnson"),
    )

    result = asyncio.run(sales_extraction.extract_lead(query))
    assert result.status == "success"
    assert result.fields.company == "Johnson & Johnson"
    assert result.rejected_fields == {}
    assert result.evidence["company"] == "I work at Johnson & Johnson"

    agent_result = asyncio.run(sales_agent.run_agent(_request(query)))
    sales = agent_result.metadata["sales"]
    assert sales["fields"]["company"] == "Johnson & Johnson"
    assert sales["lead_data_completeness_score"] == 10
    assert sales["completeness_breakdown"]["company"] == 10


def test_ampersand_and_word_conjunction_equivalence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Johnson & Johnson and Johnson and Johnson are treated equivalently."""
    # Test with ampersand
    query1 = "I work at Johnson & Johnson."
    _mock_generate_response(
        monkeypatch,
        _company_payload("Johnson & Johnson", "I work at Johnson & Johnson"),
    )
    result1 = asyncio.run(sales_extraction.extract_lead(query1))
    assert result1.fields.company == "Johnson & Johnson"

    # Test with word conjunction
    query2 = "I work at Johnson and Johnson."
    _mock_generate_response(
        monkeypatch,
        _company_payload("Johnson and Johnson", "I work at Johnson and Johnson"),
    )
    result2 = asyncio.run(sales_extraction.extract_lead(query2))
    assert result2.fields.company == "Johnson and Johnson"


def test_coordinated_companies_registry_entries() -> None:
    """Registry contains two distinct occurrences for ', and' coordination."""
    query = "I work at Johnson and Johnson, and Acme Corp. That company is not my employer."
    occurrences = _registry_for(query)
    assert len(occurrences) == 2
    values = [(occ.value, occ.start, occ.end, occ.sentence_index, occ.clause_index) for occ in occurrences]
    # First company: Johnson and Johnson
    assert ("Johnson and Johnson", 10, 29, 0, 0) in values
    # Second company: Acme Corp
    assert ("Acme Corp", 35, 44, 0, 2) in values
    # No overlap
    occ1, occ2 = occurrences[0], occurrences[1]
    assert occ1.end <= occ2.start or occ2.end <= occ1.start


def test_coordinated_companies_independent_correction(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Each coordinated company is corrected independently."""
    query = "I work at Johnson and Johnson, and Acme Corp. That company is not my employer."

    # Johnson and Johnson proposed -> accepted (correction refers to Acme Corp)
    _mock_generate_response(
        monkeypatch,
        _company_payload("Johnson and Johnson", "I work at Johnson and Johnson"),
    )
    result = asyncio.run(sales_extraction.extract_lead(query))
    assert result.fields.company == "Johnson and Johnson"
    assert result.rejected_fields == {}

    # Acme Corp proposed -> rejected (correction refers to Acme Corp)
    _mock_generate_response(
        monkeypatch,
        _company_payload("Acme Corp", "Acme Corp"),
    )
    result = asyncio.run(sales_extraction.extract_lead(query))
    assert result.fields.company is None
    assert result.rejected_fields["company"] == POSTPOSED_CORRECTION_REASON


def test_coordinated_companies_run_agent_scoring(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Run agent scoring for coordinated companies with correction."""
    query = "I work at Johnson and Johnson, and Acme Corp. That company is not my employer."

    # Johnson and Johnson -> 10 points
    _mock_generate_response(
        monkeypatch,
        _company_payload("Johnson and Johnson", "I work at Johnson and Johnson"),
    )
    agent_result = asyncio.run(sales_agent.run_agent(_request(query)))
    sales = agent_result.metadata["sales"]
    assert sales["fields"]["company"] == "Johnson and Johnson"
    assert sales["lead_data_completeness_score"] == 10
    assert sales["completeness_breakdown"]["company"] == 10

    # Acme Corp -> 0 points (rejected)
    _mock_generate_response(
        monkeypatch,
        _company_payload("Acme Corp", "Acme Corp"),
    )
    agent_result = asyncio.run(sales_agent.run_agent(_request(query)))
    sales = agent_result.metadata["sales"]
    assert sales["fields"]["company"] is None
    assert sales["rejected_fields"]["company"] == POSTPOSED_CORRECTION_REASON
    assert sales["lead_data_completeness_score"] == 0
    assert sales["completeness_breakdown"]["company"] == 0
    assert "Acme Corp" not in agent_result.answer


def test_coordinated_companies_affirmative_both_accepted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Both coordinated companies accepted when no correction."""
    query = "I work at Johnson and Johnson, and Acme Corp."

    # Johnson and Johnson
    _mock_generate_response(
        monkeypatch,
        _company_payload("Johnson and Johnson", "I work at Johnson and Johnson"),
    )
    result = asyncio.run(sales_extraction.extract_lead(query))
    assert result.fields.company == "Johnson and Johnson"
    assert result.rejected_fields == {}

    # Acme Corp
    _mock_generate_response(
        monkeypatch,
        _company_payload("Acme Corp", "Acme Corp"),
    )
    result = asyncio.run(sales_extraction.extract_lead(query))
    assert result.fields.company == "Acme Corp"
    assert result.rejected_fields == {}


def test_research_and_development_inc_affirmative_accepted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Research and Development Inc. accepted as complete company name."""
    query = "I work at Research and Development Inc."
    _mock_generate_response(
        monkeypatch,
        _company_payload("Research and Development Inc", "I work at Research and Development Inc"),
    )

    result = asyncio.run(sales_extraction.extract_lead(query))
    assert result.status == "success"
    assert result.fields.company == "Research and Development Inc"
    assert result.rejected_fields == {}
    assert result.evidence["company"] == "I work at Research and Development Inc"


def test_partial_candidate_rejected_from_complete_company(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Partial candidate (e.g., 'Johnson' from 'Johnson and Johnson') is rejected."""
    query = "I work at Johnson and Johnson."
    _mock_generate_response(
        monkeypatch,
        _company_payload("Johnson", "Johnson"),
    )

    result = asyncio.run(sales_extraction.extract_lead(query))
    assert result.status == "success"
    assert result.fields.company is None
    assert "company" in result.rejected_fields
    assert "company" not in result.evidence


AMBIGUOUS_REASON = (
    "Ambiguous company coordination: multiple companies joined without a comma."
)


@pytest.mark.parametrize(
    "candidate_value, candidate_evidence",
    [
        ("Johnson and Johnson", "I work at Johnson and Johnson and Acme Corp"),
        ("Acme Corp", "I work at Johnson and Johnson and Acme Corp"),
        ("Johnson and Johnson and Acme Corp", "I work at Johnson and Johnson and Acme Corp"),
    ],
)
def test_ambiguous_coordination_all_candidates_rejected(
    monkeypatch: pytest.MonkeyPatch,
    candidate_value: str,
    candidate_evidence: str,
) -> None:
    """All candidates from an ambiguous uncomma'd coordination are rejected with
    the ambiguity reason."""
    query = "I work at Johnson and Johnson and Acme Corp."
    _mock_generate_response(
        monkeypatch,
        _company_payload(candidate_value, candidate_evidence),
    )

    result = asyncio.run(sales_extraction.extract_lead(query))
    assert result.status == "success"
    assert result.fields.company is None
    assert result.rejected_fields["company"] == AMBIGUOUS_REASON
    assert "company" not in result.evidence


@pytest.mark.parametrize(
    "candidate_value, candidate_evidence",
    [
        ("Johnson & Johnson", "I work at Johnson & Johnson and Acme Corp"),
        ("Johnson and Johnson", "I work at Johnson & Johnson and Acme Corp"),
        ("Acme Corp", "I work at Johnson & Johnson and Acme Corp"),
    ],
)
def test_ambiguous_coordination_ampersand_variants_rejected(
    monkeypatch: pytest.MonkeyPatch,
    candidate_value: str,
    candidate_evidence: str,
) -> None:
    """Ampersand variants in ambiguous coordination receive the same rejection."""
    query = "I work at Johnson & Johnson and Acme Corp."
    _mock_generate_response(
        monkeypatch,
        _company_payload(candidate_value, candidate_evidence),
    )

    result = asyncio.run(sales_extraction.extract_lead(query))
    assert result.status == "success"
    assert result.fields.company is None
    assert result.rejected_fields["company"] == AMBIGUOUS_REASON
    assert "company" not in result.evidence


def test_unrelated_company_in_separate_sentence_not_ambiguous(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A valid, unrelated assertion remains extractable after an ambiguous group."""
    query = "I work at Johnson and Johnson and Acme Corp. I work at Example Tech."
    _mock_generate_response(
        monkeypatch,
        _company_payload("Example Tech", "I work at Example Tech."),
    )

    result = asyncio.run(sales_extraction.extract_lead(query))
    assert result.status == "success"
    assert result.fields.company == "Example Tech"
    assert result.evidence["company"] == "I work at Example Tech."
    assert result.rejected_fields == {}


def test_comma_and_coordinated_case_unchanged(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Comma-separated coordinated companies remain unchanged."""
    query = "I work at Johnson and Johnson, and Acme Corp. That company is not my employer."
    _mock_generate_response(
        monkeypatch,
        _company_payload("Johnson and Johnson", "I work at Johnson and Johnson"),
    )

    result = asyncio.run(sales_extraction.extract_lead(query))
    assert result.status == "success"
    assert result.fields.company == "Johnson and Johnson"
    assert result.rejected_fields == {}


async def _run_agent(monkeypatch: pytest.MonkeyPatch, query: str, payload: dict) -> tuple[dict, str]:
    """Helper to run the full agent pipeline with mocked LLM."""
    sales_extraction.generate_response = lambda messages: AIMessage(content=json.dumps(payload))
    request = AgentRequest(
        query=query,
        user_id="user-1",
        workspace_id="ws-1",
        conversation_id="conv-1",
        message_id="msg-1",
    )
    result = await sales_agent.run_agent(request)
    return result.metadata["sales"], result.answer


@pytest.mark.parametrize(
    "candidate_value, candidate_evidence",
    [
        ("Johnson and Johnson", "I work at Johnson and Johnson and Acme Corp"),
        ("Acme Corp", "I work at Johnson and Johnson and Acme Corp"),
        ("Johnson and Johnson and Acme Corp", "I work at Johnson and Johnson and Acme Corp"),
    ],
)
def test_ambiguous_coordination_run_agent_rejects(
    monkeypatch: pytest.MonkeyPatch,
    candidate_value: str,
    candidate_evidence: str,
) -> None:
    """All candidates from ambiguous coordination rejected via run_agent."""
    query = "I work at Johnson and Johnson and Acme Corp."
    payload = _company_payload(candidate_value, candidate_evidence)
    sales_meta, answer = asyncio.run(_run_agent(monkeypatch, query, payload))

    assert sales_meta["extraction_status"] == "success"
    assert sales_meta["fields"]["company"] is None
    assert sales_meta["rejected_fields"]["company"] == AMBIGUOUS_REASON
    assert "company" not in sales_meta["evidence"]
    assert sales_meta["completeness_breakdown"]["company"] == 0
    assert "Extracted unconfirmed lead fields" not in answer


@pytest.mark.parametrize(
    "query,evidence,expected_value,expected_reason",
    [
        (
            "I work at Johnson and Johnson and Acme Corp. "
            "I work at Johnson and Johnson.",
            "I work at Johnson and Johnson.",
            "Johnson and Johnson",
            None,
        ),
        (
            "I work at Johnson and Johnson and Acme Corp.     "
            "I work for Johnson and Johnson.",
            "I work for Johnson and Johnson.",
            "Johnson and Johnson",
            None,
        ),
        (
            "I work at Johnson and Johnson and Acme Corp. "
            "I work at Johnson and Johnson.",
            "I work at Johnson and Johnson and Acme Corp",
            None,
            AMBIGUOUS_REASON,
        ),
        (
            "I work at Johnson and Johnson and Acme Corp. "
            "I work at Johnson and Johnson. That company is not my employer.",
            "I work at Johnson and Johnson.",
            None,
            POSTPOSED_CORRECTION_REASON,
        ),
        (
            "I work at Johnson and Johnson and Acme Corp. I work at Example Tech.",
            "I work at Example Tech.",
            "Example Tech",
            None,
        ),
    ],
    ids=[
        "unique-safe-repeat",
        "unique-safe-repeat-after-whitespace",
        "evidence-selects-ambiguous-occurrence",
        "correction-after-safe-repeat",
        "unrelated-company-stays-independent",
    ],
)
def test_occurrence_scoped_ambiguous_evidence_through_extractor_and_agent(
    monkeypatch: pytest.MonkeyPatch,
    query: str,
    evidence: str,
    expected_value: str | None,
    expected_reason: str | None,
) -> None:
    candidate = "Johnson and Johnson" if expected_value != "Example Tech" else "Example Tech"
    _mock_generate_response(monkeypatch, _company_payload(candidate, evidence))

    extraction_result = asyncio.run(sales_extraction.extract_lead(query))
    assert extraction_result.status == "success"
    assert extraction_result.fields.company == expected_value
    assert extraction_result.rejected_fields.get("company") == expected_reason
    if expected_value is None:
        assert "company" not in extraction_result.evidence
    else:
        assert extraction_result.evidence["company"] == evidence

    agent_result = asyncio.run(sales_agent.run_agent(_request(query)))
    sales = agent_result.metadata["sales"]
    assert sales["fields"]["company"] == expected_value
    assert sales["rejected_fields"].get("company") == expected_reason
    assert sales["completeness_breakdown"]["company"] == (
        10 if expected_value is not None else 0
    )
    assert sales["unconfirmed"] is True
    if expected_value is None:
        assert "company" not in sales["evidence"]
        assert candidate not in agent_result.answer
    else:
        assert sales["evidence"]["company"] == evidence


@pytest.mark.parametrize(
    "evidence",
    [
        "I work at Johnson and Johnson",
        "I work at Johnson and Johnson. I work at Johnson and Johnson and Acme Corp",
        "Johnson and Johnson",
    ],
    ids=["repeated-quote", "overlaps-two-assertions", "company-only-quote"],
)
def test_non_unique_evidence_cannot_select_safe_ambiguous_component(
    monkeypatch: pytest.MonkeyPatch, evidence: str
) -> None:
    query = (
        "I work at Johnson and Johnson. "
        "I work at Johnson and Johnson and Acme Corp."
    )
    _mock_generate_response(
        monkeypatch,
        _company_payload("Johnson and Johnson", evidence),
    )

    result = asyncio.run(sales_extraction.extract_lead(query))
    assert result.fields.company is None
    assert result.rejected_fields["company"] == AMBIGUOUS_REASON
    assert "company" not in result.evidence

    agent_result = asyncio.run(sales_agent.run_agent(_request(query)))
    sales = agent_result.metadata["sales"]
    assert sales["fields"]["company"] is None
    assert sales["rejected_fields"]["company"] == AMBIGUOUS_REASON
    assert sales["completeness_breakdown"]["company"] == 0
    assert "Johnson and Johnson" not in agent_result.answer


def test_ambiguous_group_offsets_round_trip_original_whitespace_query(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    query = (
        "🙂  I work at Example Tech. \t  "
        "I work at Johnson and Johnson and Acme Corp."
    )
    expected_construction = "Johnson and Johnson and Acme Corp"
    captured: list[tuple[str, sales_extraction.EntityRegistry]] = []
    build_registry = sales_extraction._build_entity_registry

    def capture_registry(*args, **kwargs):
        registry = build_registry(*args, **kwargs)
        captured.append((args[1], registry))
        return registry

    monkeypatch.setattr(sales_extraction, "_build_entity_registry", capture_registry)
    _mock_generate_response(
        monkeypatch,
        _company_payload(
            "Johnson and Johnson",
            "I work at Johnson and Johnson and Acme Corp",
        ),
    )

    result = asyncio.run(sales_extraction.extract_lead(query))
    assert result.fields.company is None
    assert result.rejected_fields["company"] == AMBIGUOUS_REASON
    assert captured
    registry_query, registry = captured[0]
    assert registry_query == query
    assert len(registry.ambiguous_coordination_groups) == 1
    group = registry.ambiguous_coordination_groups[0]
    start, end = group.full_span
    assert query[start:end] == expected_construction
    assert group.components == (
        ("johnson", "and", "johnson"),
        ("acme", "corp"),
    )
    assert group.full_canonical == (
        "johnson", "and", "johnson", "and", "acme", "corp"
    )
