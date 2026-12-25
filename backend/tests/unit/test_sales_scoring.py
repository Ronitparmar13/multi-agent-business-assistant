from __future__ import annotations

import pytest

from app.agents.sales_agent.scoring import (
    COMPLETENESS_RUBRIC_VERSION,
    DEFAULT_COMPLETENESS_WEIGHTS,
    score_lead_data_completeness,
    validate_completeness_weights,
)
from app.agents.sales_agent.schemas import LeadFields

FULL_FIELDS = LeadFields(
    contact_name="Asha Patel",
    contact_email="asha@example.com",
    contact_phone="+91 98765 43210",
    company="Example Tech",
    interest="bulk earbuds",
    budget="5 lakh rupees",
    timeline="this quarter",
)


def test_all_fields_present_with_source_scores_100() -> None:
    result = score_lead_data_completeness(FULL_FIELDS, source="chat")

    assert result.lead_data_completeness_score == 100
    assert result.breakdown == {
        "contact_name": 10,
        "contact_email": 15,
        "contact_phone": 10,
        "company": 10,
        "interest": 20,
        "budget": 15,
        "timeline": 15,
        "source": 5,
    }
    assert result.rubric_version == COMPLETENESS_RUBRIC_VERSION
    assert result.missing_fields == []
    assert result.invalid_fields == []


def test_missing_source_scores_95() -> None:
    result = score_lead_data_completeness(FULL_FIELDS, source=None)

    assert result.lead_data_completeness_score == 95
    assert result.breakdown["source"] == 0
    assert result.missing_fields == ["source"]


def test_all_fields_missing_scores_0() -> None:
    result = score_lead_data_completeness(LeadFields(), source=None)

    assert result.lead_data_completeness_score == 0
    assert all(points == 0 for points in result.breakdown.values())
    assert result.missing_fields == [
        "contact_name",
        "contact_email",
        "contact_phone",
        "company",
        "interest",
        "budget",
        "timeline",
        "source",
    ]
    assert result.invalid_fields == []


def test_invalid_fields_receive_zero_points() -> None:
    fields = LeadFields(
        contact_name="Asha Patel",
        contact_email="not-an-email",
        contact_phone="12345",
        company="Example Tech",
        interest="bulk earbuds",
        budget="5 lakh rupees",
        timeline="this quarter",
    )

    result = score_lead_data_completeness(fields, source="chat")

    assert result.breakdown["contact_email"] == 0
    assert result.breakdown["contact_phone"] == 0
    assert result.invalid_fields == ["contact_email", "contact_phone"]
    assert result.missing_fields == []
    assert result.lead_data_completeness_score == 10 + 10 + 20 + 15 + 15 + 5


def test_custom_weights_are_used_and_still_validated() -> None:
    weights = {name: 0 for name in DEFAULT_COMPLETENESS_WEIGHTS}
    weights["contact_name"] = 100

    result = score_lead_data_completeness(FULL_FIELDS, source=None, weights=weights)

    assert result.lead_data_completeness_score == 100
    assert result.breakdown["contact_name"] == 100
    assert result.breakdown["contact_email"] == 0


@pytest.mark.parametrize(
    "mutate, message",
    [
        (lambda w: w.update({"contact_name": -1, "source": 6}), "nonnegative"),
        (lambda w: w.update({"source": 4}), "exactly 100"),
        (lambda w: w.update({"source": 6}), "exactly 100"),
        (lambda w: w.pop("source"), "missing fields"),
        (lambda w: w.update({"extra_field": 0}), "unknown fields"),
        (lambda w: w.update({"contact_name": True, "source": 5}), "number"),
    ],
)
def test_weight_configuration_validation_fails(mutate, message: str) -> None:
    weights = dict(DEFAULT_COMPLETENESS_WEIGHTS)
    mutate(weights)

    with pytest.raises(ValueError, match=message):
        validate_completeness_weights(weights)

    with pytest.raises(ValueError, match=message):
        score_lead_data_completeness(FULL_FIELDS, weights=weights)


def test_non_finite_weight_is_rejected() -> None:
    weights = dict(DEFAULT_COMPLETENESS_WEIGHTS)
    weights["contact_name"] = float("nan")

    with pytest.raises(ValueError, match="finite"):
        validate_completeness_weights(weights)


def test_blank_rubric_version_is_rejected() -> None:
    with pytest.raises(ValueError, match="rubric_version"):
        score_lead_data_completeness(FULL_FIELDS, rubric_version="   ")


def test_fractional_weights_with_rounding_difference_are_accepted() -> None:
    weights = {
        "contact_name": 10.1,
        "contact_email": 14.9,
        "contact_phone": 10.2,
        "company": 9.8,
        "interest": 20.3,
        "budget": 14.7,
        "timeline": 15.0,
        "source": 5.0,
    }

    validated = validate_completeness_weights(weights)
    result = score_lead_data_completeness(FULL_FIELDS, source="chat", weights=weights)

    assert sum(validated.values()) == pytest.approx(100.0)
    assert result.lead_data_completeness_score == pytest.approx(100.0)


def test_repeating_fractional_weights_are_accepted() -> None:
    third = 100.0 / 3.0
    weights = {name: 0.0 for name in DEFAULT_COMPLETENESS_WEIGHTS}
    weights["contact_name"] = third
    weights["contact_email"] = third
    weights["contact_phone"] = third

    result = score_lead_data_completeness(FULL_FIELDS, source=None, weights=weights)

    assert result.lead_data_completeness_score == pytest.approx(100.0)


def test_fractional_weights_with_inexact_float_sum_are_accepted() -> None:
    weights = {
        "contact_name": 16.9,
        "contact_email": 0.1,
        "contact_phone": 3.7,
        "company": 7.1,
        "interest": 6.1,
        "budget": 0.7,
        "timeline": 1.3,
        "source": 64.1,
    }

    assert sum(weights.values()) != 100.0
    assert sum(weights.values()) == pytest.approx(100.0)

    validated = validate_completeness_weights(weights)
    result = score_lead_data_completeness(FULL_FIELDS, source="chat", weights=weights)

    assert sum(validated.values()) == pytest.approx(100.0)
    assert result.lead_data_completeness_score == pytest.approx(100.0)


@pytest.mark.parametrize("source_weight", [4.999, 5.001])
def test_invalid_fractional_totals_are_rejected(source_weight: float) -> None:
    weights = dict(DEFAULT_COMPLETENESS_WEIGHTS)
    weights["source"] = source_weight

    with pytest.raises(ValueError, match="exactly 100"):
        validate_completeness_weights(weights)
