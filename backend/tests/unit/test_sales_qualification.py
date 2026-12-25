from __future__ import annotations

import pytest

from app.agents.sales_agent.qualification import (
    DEFAULT_QUALIFICATION_WEIGHTS,
    QUALIFICATION_RUBRIC_VERSION,
    build_persisted_scoring_payload,
    score_lead_qualification,
    validate_qualification_weights,
)
from app.agents.sales_agent.schemas import LeadExtractionResult, LeadFields
from app.agents.sales_agent.scoring import (
    COMPLETENESS_RUBRIC_VERSION,
    score_lead_data_completeness,
)


def _full_extraction() -> LeadExtractionResult:
    return LeadExtractionResult(
        status="success",
        fields=LeadFields(
            contact_name="Asha Patel",
            contact_email="asha@example.com",
            contact_phone="+91 98765 43210",
            company="Example Tech",
            interest="bulk wireless earbuds",
            budget="5 lakh rupees",
            timeline="this quarter",
        ),
        evidence={
            "contact_name": "I am Asha Patel",
            "contact_email": "asha@example.com",
            "contact_phone": "+91 98765 43210",
            "company": "from Example Tech",
            "interest": "interested in bulk wireless earbuds",
            "budget": "budget is 5 lakh rupees",
            "timeline": "timeline is this quarter",
        },
        rejected_fields={},
        errors=[],
    )


def test_default_qualification_weights_total_100() -> None:
    validated = validate_qualification_weights(DEFAULT_QUALIFICATION_WEIGHTS)
    assert sum(validated.values()) == 100.0


@pytest.mark.parametrize(
    "bad_weights",
    [
        {"interest": 100},
        {**DEFAULT_QUALIFICATION_WEIGHTS, "extra": 0},
        {**DEFAULT_QUALIFICATION_WEIGHTS, "interest": 30},
        {**DEFAULT_QUALIFICATION_WEIGHTS, "interest": -5, "budget": 55},
        {**DEFAULT_QUALIFICATION_WEIGHTS, "interest": float("nan")},
        {**DEFAULT_QUALIFICATION_WEIGHTS, "interest": True},
    ],
)
def test_invalid_qualification_weights_are_rejected(bad_weights: dict) -> None:
    with pytest.raises(ValueError):
        validate_qualification_weights(bad_weights)


def test_full_evidence_backed_high_intent_lead_scores_100() -> None:
    result = score_lead_qualification(_full_extraction())

    assert result.qualification_score == 100.0
    assert result.rubric_version == QUALIFICATION_RUBRIC_VERSION
    assert result.auto_qualified is False
    assert "not a conversion probability" in result.disclaimer.lower()
    assert set(result.qualified_signals) == set(DEFAULT_QUALIFICATION_WEIGHTS)
    assert result.missing_signals == []
    assert result.unqualified_or_rejected_signals == []
    assert result.notes == []
    assert sum(item.points_awarded for item in result.breakdown.values()) == 100.0
    assert all(item.status == "awarded" for item in result.breakdown.values())
    assert result.breakdown["budget"].evidence == "budget is 5 lakh rupees"


def test_missing_fields_never_score_positive() -> None:
    extraction = LeadExtractionResult(
        status="success",
        fields=LeadFields(),
        evidence={},
        rejected_fields={},
    )
    result = score_lead_qualification(extraction)

    assert result.qualification_score == 0.0
    assert result.qualified_signals == []
    assert len(result.missing_signals) == 7
    assert result.auto_qualified is False
    assert all(item.status == "missing" for item in result.breakdown.values())


def test_failed_extraction_scores_zero_even_if_fields_present() -> None:
    extraction = _full_extraction().model_copy(update={"status": "failed"})
    result = score_lead_qualification(extraction)

    assert result.qualification_score == 0.0
    assert result.qualified_signals == []
    assert all(item.status == "extraction_failed" for item in result.breakdown.values())
    assert any("failed" in note.lower() for note in result.notes)


def test_value_without_evidence_scores_zero_and_differs_from_completeness() -> None:
    fields = LeadFields(
        contact_name="Asha Patel",
        contact_email="asha@example.com",
        interest="bulk earbuds",
        budget="$25,000",
        timeline="Q2 2027",
    )
    extraction = LeadExtractionResult(
        status="success",
        fields=fields,
        evidence={"contact_email": "asha@example.com"},
        rejected_fields={},
    )

    completeness = score_lead_data_completeness(fields)
    qualification = score_lead_qualification(extraction)

    assert completeness.rubric_version == COMPLETENESS_RUBRIC_VERSION
    assert completeness.lead_data_completeness_score == 75.0
    assert qualification.qualification_score == 10.0
    assert qualification.qualified_signals == ["contact_email"]
    assert qualification.breakdown["budget"].status == "missing_evidence"
    assert qualification.breakdown["budget"].reason == "missing_supporting_evidence"
    assert qualification.breakdown["interest"].status == "missing_evidence"


def test_unresolved_vague_or_zero_signals_do_not_score() -> None:
    extraction = LeadExtractionResult(
        status="success",
        fields=LeadFields(
            contact_name="me",
            company="my company",
            interest="maybe analytics",
            budget="TBD",
            timeline="ASAP",
            contact_email="bad-email",
            contact_phone="123",
        ),
        evidence={
            "contact_name": "me",
            "company": "my company",
            "interest": "maybe analytics",
            "budget": "budget is TBD",
            "timeline": "ASAP",
            "contact_email": "bad-email",
            "contact_phone": "123",
        },
        rejected_fields={},
    )

    result = score_lead_qualification(extraction)
    assert result.qualification_score == 0.0
    assert result.qualified_signals == []
    assert len(result.unqualified_or_rejected_signals) == 7
    assert result.breakdown["timeline"].reason == "timeline_lacks_explicit_timeframe"
    assert result.breakdown["budget"].reason == "unresolved_or_conditional_budget"
    assert result.breakdown["contact_email"].reason == "invalid_email_format"
    assert result.breakdown["contact_phone"].reason == "invalid_phone_syntax"
    assert result.breakdown["company"].reason == "placeholder_or_non_specific_value"


def test_zero_or_negated_budget_scores_zero() -> None:
    for bad_budget in ("$0", "0 USD", "no budget"):
        extraction = LeadExtractionResult(
            status="success",
            fields=LeadFields(budget=bad_budget, interest="CRM software"),
            evidence={"budget": bad_budget, "interest": "CRM software"},
        )
        result = score_lead_qualification(extraction)
        assert result.breakdown["budget"].points_awarded == 0.0
        assert result.breakdown["budget"].reason == "zero_or_negated_budget"
        assert result.qualification_score == 25.0


def test_rejected_contradictory_fields_score_zero_and_preserve_valid_fields() -> None:
    extraction = LeadExtractionResult(
        status="success",
        fields=LeadFields(
            contact_name="Rohan Mehta",
            contact_email="rohan@acme.io",
            interest="warehouse scanners",
        ),
        evidence={
            "contact_name": "Rohan Mehta",
            "contact_email": "rohan@acme.io",
            "interest": "looking for warehouse scanners",
        },
        rejected_fields={
            "budget": "negated_or_contradictory",
            "timeline": "conditional_timeline",
        },
    )

    result = score_lead_qualification(extraction)
    assert result.qualification_score == 40.0  # interest 25 + email 10 + name 5
    assert result.breakdown["budget"].status == "rejected"
    assert result.breakdown["budget"].reason == "negated_or_contradictory"
    assert result.breakdown["timeline"].status == "rejected"
    assert "budget" in result.unqualified_or_rejected_signals
    assert "timeline" in result.unqualified_or_rejected_signals
    assert any("budget: rejected by validation" in note for note in result.notes)


def test_concrete_timeline_and_budget_variants_qualify() -> None:
    for budget, timeline in (
        ("$12,000", "within 30 days"),
        ("10-20k USD", "Q3 2027"),
        ("EUR 5000", "May 2027"),
        ("2.5 lakh", "next month"),
    ):
        extraction = LeadExtractionResult(
            status="success",
            fields=LeadFields(budget=budget, timeline=timeline),
            evidence={"budget": budget, "timeline": timeline},
        )
        result = score_lead_qualification(extraction)
        assert result.qualification_score == 45.0, (budget, timeline, result.breakdown)


def test_persisted_scoring_payload_keeps_completeness_and_qualification_separate() -> None:
    extraction = _full_extraction()
    completeness = score_lead_data_completeness(extraction.fields, source="web_chat")
    qualification = score_lead_qualification(extraction)

    payload = build_persisted_scoring_payload(completeness, qualification)
    assert payload["lead_score_source"] == "qualification"
    assert payload["completeness"]["rubric_version"] == COMPLETENESS_RUBRIC_VERSION
    assert payload["completeness"]["lead_data_completeness_score"] == 100.0
    assert payload["qualification"]["rubric_version"] == QUALIFICATION_RUBRIC_VERSION
    assert payload["qualification"]["qualification_score"] == 100.0
    assert payload["qualification"]["auto_qualified"] is False
    assert "not a conversion probability" in payload["disclaimer"].lower()


def test_blank_rubric_version_rejected() -> None:
    with pytest.raises(ValueError, match="rubric_version"):
        score_lead_qualification(_full_extraction(), rubric_version="   ")
