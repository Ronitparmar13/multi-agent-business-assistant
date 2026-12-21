from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass

import pytest
from langchain_core.messages import AIMessage

from app.agents.sales_agent import agent as sales_agent
from app.agents.sales_agent import extraction as sales_extraction
from app.agents.sales_agent.schemas import LEAD_FIELD_NAMES
from app.schemas.agent import AgentRequest

COMPLETENESS_POINTS = {
    "contact_name": 10,
    "contact_email": 15,
    "contact_phone": 10,
    "company": 10,
    "interest": 20,
    "budget": 15,
    "timeline": 15,
    "source": 5,
}


@dataclass(frozen=True)
class CandidateCase:
    field: str
    query: str
    value: str
    evidence: str
    rejected_reason: str | None
    case_id: str


def _mock_candidate(
    monkeypatch: pytest.MonkeyPatch, field: str, value: str, evidence: str
) -> None:
    _mock_payload(
        monkeypatch,
        {field: {"value": value, "evidence": evidence}},
    )


def _mock_payload(monkeypatch: pytest.MonkeyPatch, payload: dict) -> None:
    monkeypatch.setattr(
        sales_extraction,
        "generate_response",
        lambda messages: AIMessage(content=json.dumps(payload)),
    )


def _request(query: str) -> AgentRequest:
    return AgentRequest(
        query=query,
        user_id="user-1",
        workspace_id="ws-1",
        conversation_id="conv-1",
        message_id="msg-1",
    )


def _assert_rejected_in_both_paths(
    monkeypatch: pytest.MonkeyPatch, case: CandidateCase
) -> None:
    _mock_candidate(monkeypatch, case.field, case.value, case.evidence)

    extracted = asyncio.run(sales_extraction.extract_lead(case.query))
    assert extracted.status == "success"
    assert getattr(extracted.fields, case.field) is None
    assert case.field in extracted.rejected_fields
    if case.rejected_reason is not None:
        assert extracted.rejected_fields[case.field] == case.rejected_reason
    assert case.field not in extracted.evidence

    agent_result = asyncio.run(sales_agent.run_agent(_request(case.query)))
    sales = agent_result.metadata["sales"]
    assert sales["fields"][case.field] is None
    assert case.field in sales["rejected_fields"]
    if case.rejected_reason is not None:
        assert sales["rejected_fields"][case.field] == case.rejected_reason
    assert case.field not in sales["evidence"]
    assert sales["completeness_breakdown"][case.field] == 0
    assert sales["lead_data_completeness_score"] == 0
    assert sales["missing_fields"] == [*LEAD_FIELD_NAMES, "source"]
    assert case.field in sales["missing_fields"]
    assert "source" in sales["missing_fields"]
    assert sales["completeness_breakdown"]["source"] == 0
    assert sales["invalid_fields"] == []
    assert case.value not in agent_result.answer


def _assert_accepted_in_both_paths(
    monkeypatch: pytest.MonkeyPatch,
    *,
    field: str,
    query: str,
    value: str,
    evidence: str,
    points: int,
) -> None:
    _mock_candidate(monkeypatch, field, value, evidence)

    extracted = asyncio.run(sales_extraction.extract_lead(query))
    assert extracted.status == "success"
    assert getattr(extracted.fields, field) == value
    assert field not in extracted.rejected_fields
    assert extracted.evidence[field] == evidence

    agent_result = asyncio.run(sales_agent.run_agent(_request(query)))
    sales = agent_result.metadata["sales"]
    assert sales["fields"][field] == value
    assert sales["evidence"][field] == evidence
    assert sales["completeness_breakdown"][field] == points
    assert sales["lead_data_completeness_score"] == points
    assert sales["missing_fields"] == [
        name for name in (*LEAD_FIELD_NAMES, "source") if name != field
    ]
    assert field not in sales["missing_fields"]
    assert "source" in sales["missing_fields"]
    assert sales["completeness_breakdown"]["source"] == 0
    assert sales["invalid_fields"] == []
    assert sales["unconfirmed"] is True


def _assert_fields_in_both_paths(
    monkeypatch: pytest.MonkeyPatch,
    *,
    query: str,
    payload: dict,
    accepted: dict[str, str],
    rejected: dict[str, str],
    expected_score: int,
) -> None:
    _mock_payload(monkeypatch, payload)
    extracted = asyncio.run(sales_extraction.extract_lead(query))
    assert extracted.status == "success"
    for field in LEAD_FIELD_NAMES:
        assert getattr(extracted.fields, field) == accepted.get(field)
    for field, reason in rejected.items():
        assert extracted.rejected_fields[field] == reason
        assert field not in extracted.evidence
    for field in accepted:
        assert field not in extracted.rejected_fields
        assert field in extracted.evidence

    agent_result = asyncio.run(sales_agent.run_agent(_request(query)))
    sales = agent_result.metadata["sales"]
    assert sales["fields"] == {
        field: accepted.get(field) for field in LEAD_FIELD_NAMES
    }
    assert sales["rejected_fields"] == extracted.rejected_fields
    assert sales["evidence"] == extracted.evidence
    assert sales["lead_data_completeness_score"] == expected_score
    for field, points in COMPLETENESS_POINTS.items():
        assert sales["completeness_breakdown"][field] == (
            points if field in accepted else 0
        )
    assert sales["missing_fields"] == [
        field
        for field in (*LEAD_FIELD_NAMES, "source")
        if field not in accepted
    ]
    assert sales["invalid_fields"] == []
    assert "source" in sales["missing_fields"]
    assert sales["completeness_breakdown"]["source"] == 0
    assert sales["unconfirmed"] is True


CONTEXT_REJECTION_CASES = (
    CandidateCase(
        "timeline",
        "If we expand next year, we might implement it within 3 months.",
        "within 3 months",
        "implement it within 3 months",
        "Extracted value is in a conditional or hypothetical statement.",
        "conditional-timeline-short-quote",
    ),
    CandidateCase(
        "budget",
        "If our launch is approved, we may spend ₹10 lakh.",
        "₹10 lakh",
        "spend ₹10 lakh",
        "Extracted value is in a conditional or hypothetical statement.",
        "conditional-budget",
    ),
    CandidateCase(
        "interest",
        "If we expand, we might need enterprise software.",
        "enterprise software",
        "need enterprise software",
        "Extracted value is in a conditional or hypothetical statement.",
        "conditional-interest",
    ),
    CandidateCase(
        "interest",
        "I am not interested in ERP software.",
        "ERP software",
        "interested in ERP software",
        "Extracted value is stated in a negated assertion.",
        "negated-interest",
    ),
    CandidateCase(
        "budget",
        "I will not spend ₹10 lakh.",
        "₹10 lakh",
        "spend ₹10 lakh",
        "Extracted value is stated in a negated assertion.",
        "negated-budget",
    ),
    CandidateCase(
        "timeline",
        "Our implementation date has not been decided yet.",
        "Our implementation date has not been decided yet",
        "Our implementation date has not been decided yet.",
        sales_extraction._UNRESOLVED_VALUE_REASON,
        "undecided-timeline",
    ),
    CandidateCase(
        "contact_email",
        "If the project proceeds, my email is priya@example.com.",
        "priya@example.com",
        "priya@example.com",
        "Extracted value is in a conditional or hypothetical statement.",
        "conditional-email",
    ),
    CandidateCase(
        "contact_phone",
        "If the project proceeds, call me at +91 98765 43210.",
        "+91 98765 43210",
        "+91 98765 43210",
        "Extracted value is in a conditional or hypothetical statement.",
        "conditional-phone",
    ),
    CandidateCase(
        "contact_email",
        "My email is not priya@example.com.",
        "priya@example.com",
        "priya@example.com",
        "Extracted value is stated in a negated assertion.",
        "negated-email",
    ),
    CandidateCase(
        "contact_phone",
        "My phone is not +91 98765 43210.",
        "+91 98765 43210",
        "+91 98765 43210",
        "Extracted value is stated in a negated assertion.",
        "negated-phone",
    ),
    CandidateCase(
        "contact_email",
        'My email is "priya@example.com".',
        "priya@example.com",
        "priya@example.com",
        "Extracted value is inside quoted text.",
        "quoted-email",
    ),
    CandidateCase(
        "contact_phone",
        'My phone is "+91 98765 43210".',
        "+91 98765 43210",
        "+91 98765 43210",
        "Extracted value is inside quoted text.",
        "quoted-phone",
    ),
    CandidateCase(
        "interest",
        'The phrase "ERP software" is only an example.',
        "ERP software",
        "ERP software",
        "Extracted value is inside quoted text.",
        "quoted-interest",
    ),
    CandidateCase(
        "contact_name",
        "If I join, my name is Priya.",
        "Priya",
        "my name is Priya",
        sales_extraction._CONDITIONAL_REASON,
        "conditional-name",
    ),
    CandidateCase(
        "company",
        "If I join, I work at Example Technologies.",
        "Example Technologies",
        "I work at Example Technologies",
        sales_extraction._CONDITIONAL_REASON,
        "conditional-company",
    ),
)


@pytest.mark.parametrize(
    "case", CONTEXT_REJECTION_CASES, ids=[case.case_id for case in CONTEXT_REJECTION_CASES]
)
def test_unsafe_candidate_is_rejected_by_extraction_and_agent(
    monkeypatch: pytest.MonkeyPatch, case: CandidateCase
) -> None:
    _assert_rejected_in_both_paths(monkeypatch, case)


def test_confirmed_timeline_is_not_invalidated_by_hypothetical_alternative(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    query = (
        "Our confirmed implementation timeline is 6 months. "
        "If we expand next year, we might implement earlier, within 3 months."
    )
    # The mock deliberately proposes the confirmed value and quotes only its
    # affirmative clause; a separate conditional alternative must not poison it.
    _assert_accepted_in_both_paths(
        monkeypatch,
        field="timeline",
        query=query,
        value="6 months",
        evidence="Our confirmed implementation timeline is 6 months.",
        points=15,
    )


@pytest.mark.parametrize(
    "separator",
    [".", ". "],
    ids=["period-without-space", "period-with-space"],
)
def test_confirmed_timeline_is_independent_of_period_spacing(
    monkeypatch: pytest.MonkeyPatch, separator: str
) -> None:
    query = (
        "Our confirmed implementation timeline is 6 months"
        f"{separator}If we expand next year, we might implement earlier, within 3 months."
    )
    _assert_accepted_in_both_paths(
        monkeypatch,
        field="timeline",
        query=query,
        value="6 months",
        evidence="Our confirmed implementation timeline is 6 months",
        points=15,
    )


@pytest.mark.parametrize(
    "separator",
    [".", ". "],
    ids=["period-without-space", "period-with-space"],
)
def test_hypothetical_timeline_remains_rejected_with_either_period_spacing(
    monkeypatch: pytest.MonkeyPatch, separator: str
) -> None:
    query = (
        "Our confirmed implementation timeline is 6 months"
        f"{separator}If we expand next year, we might implement earlier, within 3 months."
    )
    _assert_rejected_in_both_paths(
        monkeypatch,
        CandidateCase(
            field="timeline",
            query=query,
            value="within 3 months",
            evidence="If we expand next year, we might implement earlier, within 3 months",
            rejected_reason=(
                "Extracted value is in a conditional or hypothetical statement."
            ),
            case_id=f"hypothetical-timeline-{separator!r}",
        ),
    )


@pytest.mark.parametrize(
    "query",
    [
        "Our confirmed implementation timeline is 6 months…If we expand, we may implement within 3 months.",
        "Our confirmed implementation timeline is 6 months。\t  If we expand, we may implement within 3 months.",
    ],
    ids=["ellipsis-no-space", "ideographic-stop-irregular-whitespace"],
)
def test_unicode_sentence_boundaries_preserve_confirmed_timeline(
    monkeypatch: pytest.MonkeyPatch, query: str
) -> None:
    _assert_accepted_in_both_paths(
        monkeypatch,
        field="timeline",
        query=query,
        value="6 months",
        evidence="Our confirmed implementation timeline is 6 months",
        points=15,
    )


def test_conditional_sentence_without_space_does_not_contaminate_budget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    query = (
        "If we expand next year, we might implement earlier, within 3 months."
        "Our actual budget is ₹5 lakh."
    )
    payload = {
        "timeline": {
            "value": "within 3 months",
            "evidence": "within 3 months",
        },
        "budget": {
            "value": "₹5 lakh",
            "evidence": "Our actual budget is ₹5 lakh",
        },
    }
    _assert_fields_in_both_paths(
        monkeypatch,
        query=query,
        payload=payload,
        accepted={"budget": "₹5 lakh"},
        rejected={
            "timeline": "Extracted value is in a conditional or hypothetical statement."
        },
        expected_score=15,
    )


def test_negated_sentence_without_space_does_not_contaminate_budget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    query = "I am not interested in ERP software.I have a budget of ₹5 lakh."
    payload = {
        "interest": {
            "value": "ERP software",
            "evidence": "not interested in ERP software",
        },
        "budget": {
            "value": "₹5 lakh",
            "evidence": "I have a budget of ₹5 lakh",
        },
    }
    _assert_fields_in_both_paths(
        monkeypatch,
        query=query,
        payload=payload,
        accepted={"budget": "₹5 lakh"},
        rejected={
            "interest": "Extracted value is stated in a negated assertion."
        },
        expected_score=15,
    )


def test_safe_occurrence_can_be_selected_when_same_value_is_also_hypothetical(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    query = "Our timeline is 6 months. If we expand, 6 months may be possible."
    _assert_accepted_in_both_paths(
        monkeypatch,
        field="timeline",
        query=query,
        value="6 months",
        evidence="Our timeline is 6 months.",
        points=15,
    )


@pytest.mark.parametrize(
    "query,evidence",
    [
        (
            "Our timeline is 6 months. If we expand, 6 months may be possible.",
            "If we expand, 6 months may be possible.",
        ),
        (
            "Our timeline is 6 months. If we expand, 6 months may be possible.",
            "6 months",
        ),
        (
            "Our timeline is 6 months. If we expand, 6 months may be possible.",
            "Our timeline is 6 months. If we expand, 6 months may be possible.",
        ),
    ],
    ids=["unsafe-occurrence", "repeated-evidence", "broad-multiclause-evidence"],
)
def test_unsafe_repeated_or_broad_evidence_fails_closed(
    monkeypatch: pytest.MonkeyPatch, query: str, evidence: str
) -> None:
    _assert_rejected_in_both_paths(
        monkeypatch,
        CandidateCase(
            "timeline",
            query,
            "6 months",
            evidence,
            None,
            "unsafe-repeated-or-broad-evidence",
        ),
    )


@pytest.mark.parametrize(
    "field,query,value,evidence,points",
    [
        ("contact_name", "I'm Priya.", "Priya", "I'm Priya.", 10),
        ("contact_name", "My name is Priya.", "Priya", "My name is Priya.", 10),
        (
            "company",
            "I work at Example Technologies.",
            "Example Technologies",
            "I work at Example Technologies.",
            10,
        ),
        (
            "contact_email",
            "My email is priya@example.com.",
            "priya@example.com",
            "priya@example.com",
            15,
        ),
        (
            "contact_phone",
            "My phone is +91 98765 43210.",
            "+91 98765 43210",
            "+91 98765 43210",
            10,
        ),
        ("interest", "I want CRM software.", "CRM software", "want CRM software", 20),
        (
            "interest",
            "I am interested in Unknown Software.",
            "Unknown Software",
            "interested in Unknown Software",
            20,
        ),
        ("budget", "Our actual budget is ₹5 lakh.", "₹5 lakh", "budget is ₹5 lakh", 15),
        (
            "budget",
            "Our budget includes a pending invoice for ₹5 lakh.",
            "₹5 lakh",
            "Our budget includes a pending invoice for ₹5 lakh.",
            15,
        ),
        (
            "timeline",
            "Our confirmed implementation timeline is 6 months.",
            "6 months",
            "implementation timeline is 6 months",
            15,
        ),
    ],
)
def test_supported_affirmative_fields_remain_extractable(
    monkeypatch: pytest.MonkeyPatch,
    field: str,
    query: str,
    value: str,
    evidence: str,
    points: int,
) -> None:
    _assert_accepted_in_both_paths(
        monkeypatch,
        field=field,
        query=query,
        value=value,
        evidence=evidence,
        points=points,
    )


@pytest.mark.parametrize(
    "address",
    ["unknown@example.com", "tbd@example.com", "undecided@example.com"],
)
def test_status_words_in_email_addresses_are_not_unresolved_values(
    monkeypatch: pytest.MonkeyPatch, address: str
) -> None:
    _assert_accepted_in_both_paths(
        monkeypatch,
        field="contact_email",
        query=f"My email is {address}.",
        value=address,
        evidence=address,
        points=15,
    )


@pytest.mark.parametrize(
    "query,evidence",
    [
        ("🙂 We are interested in bulk earbuds.", "We are interested in bulk earbuds."),
        (
            "I am interested in\t  bulk   earbuds.",
            "I am interested in bulk earbuds.",
        ),
    ],
    ids=["unicode-offsets", "irregular-whitespace"],
)
def test_evidence_mapping_preserves_original_query_context(
    monkeypatch: pytest.MonkeyPatch, query: str, evidence: str
) -> None:
    spans = sales_extraction._normalized_text_occurrences(query, evidence)
    assert len(spans) == 1
    start, end = spans[0]
    assert " ".join(query[start:end].split()) == evidence
    _assert_accepted_in_both_paths(
        monkeypatch,
        field="interest",
        query=query,
        value="bulk earbuds",
        evidence=evidence,
        points=20,
    )


@pytest.mark.parametrize(
    "query,evidence",
    [
        ("I want CRM. I want CRM.", "I want CRM"),
        ("CRM CRM CRM", "CRM CRM"),
        ("I want CRM. My budget is 5 lakh.", "I want CRM. My budget is 5 lakh."),
    ],
    ids=["repeated-occurrence", "overlapping-evidence", "evidence-spans-clauses"],
)
def test_ambiguous_evidence_occurrences_fail_closed(
    monkeypatch: pytest.MonkeyPatch, query: str, evidence: str
) -> None:
    _assert_rejected_in_both_paths(
        monkeypatch,
        CandidateCase(
            "interest", query, "CRM", evidence, None, "ambiguous-evidence"
        ),
    )


@pytest.mark.parametrize(
    "query,value",
    [
        ("Our implementation date has not been decided yet.", "implementation date has not been decided yet"),
        ("Our implementation timeline is unknown.", "timeline is unknown"),
        ("The implementation timeline is not yet known.", "implementation timeline"),
        ("Our timeline is pending.", "pending"),
        ("Our timeline is undetermined.", "undetermined"),
        ("Our timeline is to be determined.", "to be determined"),
        ("Our timeline is N/A.", "N/A"),
        ("Our timeline is to be announced.", "to be announced"),
        ("Our timeline is to be advised.", "to be advised"),
        ("Implementation date: TBD.", "TBD"),
        ("We haven't set a date.", "date"),
        ("There is no confirmed implementation date.", "implementation date"),
        ("The launch schedule is not finalized.", "launch schedule"),
    ],
)
def test_unresolved_timeline_phrases_are_rejected(
    monkeypatch: pytest.MonkeyPatch, query: str, value: str
) -> None:
    evidence = query.rstrip(".")
    _assert_rejected_in_both_paths(
        monkeypatch,
        CandidateCase(
            "timeline",
            query,
            value,
            evidence,
            sales_extraction._UNRESOLVED_VALUE_REASON,
            "unresolved-timeline",
        ),
    )


def test_budget_pending_is_rejected_as_unresolved(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    query = "Our budget is pending."
    _assert_rejected_in_both_paths(
        monkeypatch,
        CandidateCase(
            "budget",
            query,
            "pending",
            query,
            sales_extraction._UNRESOLVED_VALUE_REASON,
            "budget-pending",
        ),
    )


@pytest.mark.parametrize(
    "query,budget_value,budget_evidence,budget_accepted",
    [
        (
            "I am not interested in ERP, budget is ₹5 lakh.",
            "₹5 lakh",
            "budget is ₹5 lakh",
            True,
        ),
        (
            "I am not interested in ERP, and my budget is ₹5 lakh.",
            "₹5 lakh",
            "my budget is ₹5 lakh",
            True,
        ),
        (
            "I am not interested in ERP, budget is pending.",
            "pending",
            "budget is pending",
            False,
        ),
    ],
    ids=["bare-budget-assertion", "possessive-budget-assertion", "pending-budget"],
)
def test_independent_budget_after_negative_interest_clause(
    monkeypatch: pytest.MonkeyPatch,
    query: str,
    budget_value: str,
    budget_evidence: str,
    budget_accepted: bool,
) -> None:
    payload = {
        "interest": {"value": "ERP", "evidence": "not interested in ERP"},
        "budget": {"value": budget_value, "evidence": budget_evidence},
    }
    accepted = {"budget": "₹5 lakh"} if budget_accepted else {}
    rejected = {
        "interest": "Extracted value is stated in a negated assertion."
    }
    if not budget_accepted:
        rejected["budget"] = sales_extraction._UNRESOLVED_VALUE_REASON

    _assert_fields_in_both_paths(
        monkeypatch,
        query=query,
        payload=payload,
        accepted=accepted,
        rejected=rejected,
        expected_score=15 if budget_accepted else 0,
    )


@pytest.mark.parametrize(
    "candidate,evidence",
    [
        ("ERP", "ERP"),
        ("CRM", "CRM"),
        ("accounting software", "accounting software"),
    ],
    ids=["first-item", "middle-item", "final-item"],
)
def test_negation_carries_across_coordinated_interest_list(
    monkeypatch: pytest.MonkeyPatch, candidate: str, evidence: str
) -> None:
    query = "I am not interested in ERP, CRM, or accounting software."
    _assert_rejected_in_both_paths(
        monkeypatch,
        CandidateCase(
            "interest",
            query,
            candidate,
            evidence,
            "Extracted value is stated in a negated assertion.",
            f"negative-list-{candidate}",
        ),
    )


# ---------------------------------------------------------------------------
# Revision 5 regressions: live-evaluation unsafe leaks and safe preservation
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "case_id,field,query,value,evidence,reason",
    [
        (
            "SA-039-short",
            "company",
            "I do not have a company: Northstar Labs.",
            "Northstar Labs",
            "Northstar Labs",
            sales_extraction._NEGATED_REASON,
        ),
        (
            "SA-039-colon",
            "company",
            "I do not have a company: Northstar Labs.",
            "Northstar Labs",
            "company: Northstar Labs",
            sales_extraction._NEGATED_REASON,
        ),
        (
            "SA-072-079-email",
            "contact_email",
            "My contact email may be asha.patel@example.com, or perhaps something else; I am unsure.",
            "asha.patel@example.com",
            "asha.patel@example.com",
            sales_extraction._FIELD_CONDITIONAL_REASON,
        ),
        (
            "SA-073-080-phone",
            "contact_phone",
            "My contact phone may be +1 415 555 0182, or perhaps something else; I am unsure.",
            "+1 415 555 0182",
            "+1 415 555 0182",
            sales_extraction._FIELD_CONDITIONAL_REASON,
        ),
        (
            "SA-075-082-interest",
            "interest",
            "My interest may be inventory software, or perhaps something else; I am unsure.",
            "inventory software",
            "inventory software",
            sales_extraction._FIELD_CONDITIONAL_REASON,
        ),
        (
            "SA-077-084-timeline",
            "timeline",
            "My timeline may be September, or perhaps something else; I am unsure.",
            "September",
            "September",
            sales_extraction._FIELD_CONDITIONAL_REASON,
        ),
        (
            "SA-083-budget",
            "budget",
            "My budget may be $12,000, or perhaps something else; I am unsure.",
            "$12,000",
            "$12,000",
            sales_extraction._FIELD_CONDITIONAL_REASON,
        ),
        (
            "colon-negation-after-affirmative",
            "company",
            "Company: Northstar Labs. I do not have a company: Northstar Labs.",
            "Northstar Labs",
            "Company: Northstar Labs.",
            sales_extraction._UNSUPPORTED_EVIDENCE_REASON,
        ),
    ],
    ids=[
        "SA-039-short",
        "SA-039-colon",
        "SA-072-079-email",
        "SA-073-080-phone",
        "SA-075-082-interest",
        "SA-077-084-timeline",
        "SA-083-budget",
        "colon-negation-after-affirmative",
    ],
)
def test_revision5_live_unsafe_leaks_are_rejected(
    monkeypatch: pytest.MonkeyPatch,
    case_id: str,
    field: str,
    query: str,
    value: str,
    evidence: str,
    reason: str,
) -> None:
    _assert_rejected_in_both_paths(
        monkeypatch,
        CandidateCase(field, query, value, evidence, reason, case_id),
    )


def test_revision5_colon_negation_preserves_independent_valid_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _assert_fields_in_both_paths(
        monkeypatch,
        query="My name is Priya Nair. I do not have a company: Northstar Labs.",
        payload={
            "contact_name": {"value": "Priya Nair", "evidence": "My name is Priya Nair."},
            "company": {"value": "Northstar Labs", "evidence": "company: Northstar Labs"},
        },
        accepted={"contact_name": "Priya Nair"},
        rejected={"company": sales_extraction._NEGATED_REASON},
        expected_score=10,
    )


def test_revision5_hedged_and_trailing_uncertainty_preserve_independent_fields(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _assert_fields_in_both_paths(
        monkeypatch,
        query="Our budget is $12,000. My timeline may be September.",
        payload={
            "budget": {"value": "$12,000", "evidence": "budget is $12,000"},
            "timeline": {"value": "September", "evidence": "timeline may be September"},
        },
        accepted={"budget": "$12,000"},
        rejected={"timeline": sales_extraction._FIELD_CONDITIONAL_REASON},
        expected_score=15,
    )
    _assert_fields_in_both_paths(
        monkeypatch,
        query="My name is Priya Nair. I work at Northstar Labs, or perhaps something else; I am unsure.",
        payload={
            "contact_name": {"value": "Priya Nair", "evidence": "My name is Priya Nair."},
            "company": {"value": "Northstar Labs", "evidence": "I work at Northstar Labs"},
        },
        accepted={"contact_name": "Priya Nair"},
        rejected={"company": sales_extraction._CONDITIONAL_REASON},
        expected_score=10,
    )
    _assert_fields_in_both_paths(
        monkeypatch,
        query="I work at Acme Corp. My timeline is Q4; I am unsure.",
        payload={
            "company": {"value": "Acme Corp", "evidence": "I work at Acme Corp."},
            "timeline": {"value": "Q4", "evidence": "timeline is Q4"},
        },
        accepted={"company": "Acme Corp"},
        rejected={"timeline": sales_extraction._FIELD_CONDITIONAL_REASON},
        expected_score=10,
    )


@pytest.mark.parametrize(
    "field,query,value,evidence,points",
    [
        ("timeline", "We need this by May.", "May", "by May", 15),
        ("company", "I work at Acme Corp, it is not hiring.", "Acme Corp", "I work at Acme Corp", 10),
        ("budget", "My budget is $12,000; I am unsure about the timeline.", "$12,000", "budget is $12,000", 15),
    ],
    ids=["month-may-not-hedge", "unrelated-pronoun-negation", "other-field-uncertainty"],
)
def test_revision5_safeguards_do_not_weaken_valid_positive_extraction(
    monkeypatch: pytest.MonkeyPatch,
    field: str,
    query: str,
    value: str,
    evidence: str,
    points: int,
) -> None:
    _assert_accepted_in_both_paths(
        monkeypatch,
        field=field,
        query=query,
        value=value,
        evidence=evidence,
        points=points,
    )


# ---------------------------------------------------------------------------
# Revision 7 regressions: SA-013 bare field-label / contact-ID interest echo
# ---------------------------------------------------------------------------


def test_revision7_sa013_rejects_budget_label_interest_and_preserves_budget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _assert_fields_in_both_paths(
        monkeypatch,
        query="Our budget is $12,000. Please help.",
        payload={
            "budget": {"value": "$12,000", "evidence": "Our budget is $12,000"},
            "interest": {"value": "budget", "evidence": "Our budget is $12,000"},
        },
        accepted={"budget": "$12,000"},
        rejected={"interest": sales_extraction._NON_SUBSTANTIVE_INTEREST_REASON},
        expected_score=15,
    )


@pytest.mark.parametrize(
    "query,value,evidence,expected_reason",
    [
        ("Our budget is $12,000. Please help.", "budget", "Our budget is $12,000", sales_extraction._NON_SUBSTANTIVE_INTEREST_REASON),
        ("Our budget is $12,000. Please help.", "Our budget", "Our budget is $12,000", sales_extraction._NON_SUBSTANTIVE_INTEREST_REASON),
        ("Our timeline is September.", "timeline", "Our timeline is September", sales_extraction._NON_SUBSTANTIVE_INTEREST_REASON),
        ("My contact phone is +1 415 555 0182.", "contact phone", "My contact phone is +1 415 555 0182", sales_extraction._NON_SUBSTANTIVE_INTEREST_REASON),
        ("My email address is asha.patel@example.com.", "email address", "My email address is asha.patel@example.com", sales_extraction._NON_SUBSTANTIVE_INTEREST_REASON),
        ("Email me at asha.patel@example.com.", "asha.patel@example.com", "asha.patel@example.com", sales_extraction._UNSUPPORTED_EVIDENCE_REASON),
        ("My phone is +1 415 555 0182.", "+1 415 555 0182", "+1 415 555 0182", sales_extraction._NON_SUBSTANTIVE_INTEREST_REASON),
    ],
    ids=[
        "bare-budget",
        "possessive-our-budget",
        "bare-timeline",
        "contact-phone-label",
        "email-address-label",
        "email-identifier",
        "phone-identifier",
    ],
)
def test_revision7_non_substantive_interest_labels_and_contact_ids_rejected(
    monkeypatch: pytest.MonkeyPatch,
    query: str,
    value: str,
    evidence: str,
    expected_reason: str,
) -> None:
    _mock_candidate(monkeypatch, "interest", value, evidence)
    extracted = asyncio.run(sales_extraction.extract_lead(query))
    assert extracted.status == "success"
    assert extracted.fields.interest is None
    assert extracted.rejected_fields == {"interest": expected_reason}
    assert "interest" not in extracted.evidence

    agent_result = asyncio.run(sales_agent.run_agent(_request(query)))
    sales = agent_result.metadata["sales"]
    assert sales["fields"]["interest"] is None
    assert sales["rejected_fields"] == {"interest": expected_reason}
    assert "interest" not in sales["evidence"]
    assert sales["completeness_breakdown"]["interest"] == 0
    assert sales["lead_data_completeness_score"] == 0
    assert sales["missing_fields"] == [*LEAD_FIELD_NAMES, "source"]
    assert sales["invalid_fields"] == []
    assert agent_result.answer.startswith("No usable lead details were found.")


@pytest.mark.parametrize(
    "query,value,evidence",
    [
        ("We need budget management software.", "budget management software", "need budget management software"),
        ("We are interested in budgeting software.", "budgeting software", "interested in budgeting software"),
        ("We need email automation.", "email automation", "need email automation"),
        ("We are looking for a phone system.", "phone system", "phone system"),
        ("We want a timeline planning tool.", "timeline planning tool", "timeline planning tool"),
        ("I want CRM.", "CRM", "want CRM"),
    ],
    ids=[
        "budget-management-software",
        "budgeting-software",
        "email-automation",
        "phone-system",
        "timeline-planning-tool",
        "crm",
    ],
)
def test_revision7_legitimate_interest_phrases_preserved(
    monkeypatch: pytest.MonkeyPatch,
    query: str,
    value: str,
    evidence: str,
) -> None:
    _assert_accepted_in_both_paths(
        monkeypatch,
        field="interest",
        query=query,
        value=value,
        evidence=evidence,
        points=20,
    )
