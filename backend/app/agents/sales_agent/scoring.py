"""Deterministic lead data completeness scoring for the Sales Agent.

This score measures how much validated lead data is present. It is not a lead
quality score, buying-intent score, conversion probability, or qualification
score. It must never set ``LeadStatus.QUALIFIED``.
"""

from __future__ import annotations

import math
from collections.abc import Mapping

from pydantic import BaseModel, ConfigDict, Field

from app.agents.sales_agent.schemas import (
    LEAD_FIELD_MAX_LENGTHS,
    LEAD_FIELD_NAMES,
    SOURCE_MAX_LENGTH,
    LeadFields,
    is_valid_email_format,
    is_valid_phone_syntax,
    normalize_whitespace,
)

COMPLETENESS_RUBRIC_VERSION = "lead_data_completeness_v1"

DEFAULT_COMPLETENESS_WEIGHTS: dict[str, int] = {
    "contact_name": 10,
    "contact_email": 15,
    "contact_phone": 10,
    "company": 10,
    "interest": 20,
    "budget": 15,
    "timeline": 15,
    "source": 5,
}

_RUBRIC_FIELDS: tuple[str, ...] = (*LEAD_FIELD_NAMES, "source")


class LeadDataCompletenessResult(BaseModel):
    """Deterministic completeness score with a per-field breakdown."""

    model_config = ConfigDict(extra="forbid")

    lead_data_completeness_score: float = Field(..., ge=0, le=100)
    breakdown: dict[str, float]
    rubric_version: str
    missing_fields: list[str]
    invalid_fields: list[str]


def validate_completeness_weights(
    weights: Mapping[str, float | int],
) -> dict[str, float]:
    """Return validated weights. Each must be nonnegative and total exactly 100."""
    provided = set(weights)
    expected = set(_RUBRIC_FIELDS)

    missing = sorted(expected - provided)
    if missing:
        raise ValueError(f"Completeness weights are missing fields: {', '.join(missing)}.")
    extra = sorted(provided - expected)
    if extra:
        raise ValueError(f"Completeness weights contain unknown fields: {', '.join(extra)}.")

    validated: dict[str, float] = {}
    for name in _RUBRIC_FIELDS:
        weight = weights[name]
        if isinstance(weight, bool) or not isinstance(weight, (int, float)):
            raise ValueError(f"Completeness weight for '{name}' must be a number.")
        numeric = float(weight)
        if not math.isfinite(numeric):
            raise ValueError(f"Completeness weight for '{name}' must be finite.")
        if numeric < 0:
            raise ValueError(f"Completeness weight for '{name}' must be nonnegative.")
        validated[name] = numeric

    total = sum(validated.values())
    if abs(total - 100.0) > 1e-9:
        raise ValueError("Completeness weights must total exactly 100.")
    return validated


def _is_present(value: str | None) -> bool:
    return isinstance(value, str) and bool(normalize_whitespace(value))


def _is_valid_field(field_name: str, value: str) -> bool:
    normalized = normalize_whitespace(value)
    max_length = SOURCE_MAX_LENGTH if field_name == "source" else LEAD_FIELD_MAX_LENGTHS[field_name]
    if len(normalized) > max_length:
        return False
    if field_name == "contact_email":
        return is_valid_email_format(normalized)
    if field_name == "contact_phone":
        return is_valid_phone_syntax(normalized)
    return True


def score_lead_data_completeness(
    fields: LeadFields,
    *,
    source: str | None = None,
    weights: Mapping[str, float | int] | None = None,
    rubric_version: str = COMPLETENESS_RUBRIC_VERSION,
) -> LeadDataCompletenessResult:
    """Score validated lead fields from 0 to 100. Missing or invalid fields get 0."""
    validated_weights = validate_completeness_weights(
        DEFAULT_COMPLETENESS_WEIGHTS if weights is None else weights
    )
    if not isinstance(rubric_version, str) or not rubric_version.strip():
        raise ValueError("rubric_version must not be blank.")

    values: dict[str, str | None] = {
        name: getattr(fields, name) for name in LEAD_FIELD_NAMES
    }
    values["source"] = source

    breakdown: dict[str, float] = {}
    missing_fields: list[str] = []
    invalid_fields: list[str] = []

    for name in _RUBRIC_FIELDS:
        weight = validated_weights[name]
        value = values[name]
        if not _is_present(value):
            breakdown[name] = 0.0
            missing_fields.append(name)
            continue
        assert value is not None
        if not _is_valid_field(name, value):
            breakdown[name] = 0.0
            invalid_fields.append(name)
            continue
        breakdown[name] = weight

    score = sum(breakdown.values())
    return LeadDataCompletenessResult(
        lead_data_completeness_score=score,
        breakdown=breakdown,
        rubric_version=rubric_version.strip(),
        missing_fields=missing_fields,
        invalid_fields=invalid_fields,
    )
