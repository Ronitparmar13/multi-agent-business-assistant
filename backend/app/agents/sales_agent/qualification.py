"""Deterministic, evidence-backed lead qualification scoring for the Sales Agent.

This score is separate from ``score_lead_data_completeness()``. Completeness
measures whether lead fields are present and syntactically valid. Qualification
measures whether explicit, evidence-backed buying signals appear in a
successful extraction result.

Rules:
- Explicit evidence-backed buying signals only (verified ``evidence[field]``).
- No inferred budget size, urgency, company fit, or purchase intent.
- Missing, rejected, unresolved, or placeholder values score 0.
- Never sets ``LeadStatus.QUALIFIED`` automatically.
- Not a conversion probability.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.agents.sales_agent.schemas import (
    LEAD_FIELD_MAX_LENGTHS,
    LEAD_FIELD_NAMES,
    LeadExtractionResult,
    LeadFields,
    is_valid_email_format,
    is_valid_phone_syntax,
    normalize_whitespace,
)
from app.agents.sales_agent.scoring import (
    LeadDataCompletenessResult,
    score_lead_data_completeness,
)

QUALIFICATION_RUBRIC_VERSION = "lead_qualification_v1"

QUALIFICATION_DISCLAIMER = (
    "Deterministic evidence-backed buying-signal rubric score (0-100). "
    "It is not a conversion probability and does not automatically set "
    "LeadStatus.QUALIFIED."
)

DEFAULT_QUALIFICATION_WEIGHTS: dict[str, int] = {
    "interest": 25,
    "budget": 25,
    "timeline": 20,
    "contact_email": 10,
    "contact_phone": 5,
    "company": 10,
    "contact_name": 5,
}

_GENERIC_PLACEHOLDERS = frozenset(
    {
        "n/a",
        "na",
        "none",
        "null",
        "nil",
        "unknown",
        "unspecified",
        "tbd",
        "tba",
        "pending",
        "later",
        "maybe",
        "unsure",
        "not sure",
        "undecided",
        "open",
        "flexible",
        "to be determined",
        "to be decided",
        "not decided",
        "not finalized",
        "not confirmed",
        "no budget",
        "no timeline",
        "no deadline",
        "no rush",
        "eventually",
        "sometime",
        "soon",
        "asap",
        "my company",
        "our company",
        "company",
        "me",
        "myself",
    }
)

_UNRESOLVED_VALUE_PATTERN = re.compile(
    r"\b(?:tbd|tba|pending|undecided|unsure|not\s+sure|not\s+decided|"
    r"not\s+finalized|not\s+confirmed|to\s+be\s+(?:determined|decided|confirmed)|"
    r"no\s+(?:budget|timeline|deadline|urgency|rush)|"
    r"if\s+(?:approved|possible|needed)|maybe|perhaps|might|possibly|"
    r"depends|depending|hypothetically|estimate\s+later)\b",
    re.IGNORECASE,
)

# Budget requires an explicit numeric figure (optionally with currency or unit
# magnitude such as k/m/million/thousand/lakh/crore). No size tier is inferred.
_CONCRETE_BUDGET_PATTERN = re.compile(
    r"(?:[$€£¥₹]|usd|eur|gbp|inr|rs\.?|rupees?|dollars?|euros?|pounds?)?\s*"
    r"\d[\d,]*(?:\.\d+)?"
    r"(?:\s*(?:[-–—]|to)\s*(?:[$€£¥₹]\s*)?\d[\d,]*(?:\.\d+)?)?"
    r"(?:\s*(?:k|m|b|bn|million|thousand|billion|lac|lakh|lakhs|cr|crore|crores|"
    r"usd|eur|gbp|inr|rs\.?|rupees?|dollars?|euros?|pounds?))?\b",
    re.IGNORECASE,
)

# Timeline requires an explicit calendar anchor or duration expression.
# Vague urgency words like "ASAP" or "urgent" alone are NOT scored as urgency.
_CONCRETE_TIMELINE_PATTERN = re.compile(
    r"\b(?:"
    r"today|tomorrow|"
    r"q[1-4](?:\s+20\d{2})?|"
    r"20\d{2}|"
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|"
    r"jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
    r"(?:\s+\d{1,2}(?:st|nd|rd|th)?)?(?:,?\s+20\d{2})?|"
    r"\d{4}-\d{2}-\d{2}|"
    r"\d{1,2}/\d{1,2}(?:/\d{2,4})?|"
    r"(?:this|next|end\s+of(?:\s+(?:the|this|next))?)\s+(?:week|month|quarter|year)|"
    r"(?:within|in|by|over)\s+(?:the\s+next\s+)?\d+\s+(?:day|days|week|weeks|month|months|quarter|quarters|year|years)|"
    r"\d+\s+(?:day|days|week|weeks|month|months|quarter|quarters|year|years)"
    r")\b",
    re.IGNORECASE,
)

SignalStatus = Literal[
    "awarded",
    "missing",
    "missing_evidence",
    "rejected",
    "unqualified_value",
    "extraction_failed",
]

SignalProvenance = Literal[
    "conversation_extracted",
    "manually_verified",
    "missing",
    "rejected",
]


class SignalContribution(BaseModel):
    """Per-field explanation of qualification points awarded or withheld."""

    model_config = ConfigDict(extra="forbid")

    field: str
    status: SignalStatus
    provenance: SignalProvenance = "missing"
    points_awarded: float = Field(..., ge=0, le=100)
    max_points: float = Field(..., ge=0, le=100)
    value_present: bool
    evidence: str | None = None
    verified_by: str | None = None
    verified_at: str | None = None
    reason: str


class LeadQualificationResult(BaseModel):
    """Explainable deterministic qualification score separate from completeness."""

    model_config = ConfigDict(extra="forbid")

    qualification_score: float = Field(..., ge=0, le=100)
    rubric_version: str
    breakdown: dict[str, SignalContribution]
    qualified_signals: list[str]
    missing_signals: list[str]
    unqualified_or_rejected_signals: list[str]
    notes: list[str]
    auto_qualified: Literal[False] = False
    disclaimer: str = QUALIFICATION_DISCLAIMER


def validate_qualification_weights(
    weights: Mapping[str, float | int],
) -> dict[str, float]:
    """Validate nonnegative weights over the canonical lead fields totaling 100."""
    provided = set(weights)
    expected = set(LEAD_FIELD_NAMES)

    missing = sorted(expected - provided)
    if missing:
        raise ValueError(
            f"Qualification weights are missing fields: {', '.join(missing)}."
        )
    extra = sorted(provided - expected)
    if extra:
        raise ValueError(
            f"Qualification weights contain unknown fields: {', '.join(extra)}."
        )

    validated: dict[str, float] = {}
    for name in LEAD_FIELD_NAMES:
        weight = weights[name]
        if isinstance(weight, bool) or not isinstance(weight, (int, float)):
            raise ValueError(f"Qualification weight for '{name}' must be a number.")
        numeric = float(weight)
        if not math.isfinite(numeric):
            raise ValueError(f"Qualification weight for '{name}' must be finite.")
        if numeric < 0:
            raise ValueError(f"Qualification weight for '{name}' must be nonnegative.")
        validated[name] = numeric

    total = sum(validated.values())
    if abs(total - 100.0) > 1e-9:
        raise ValueError("Qualification weights must total exactly 100.")
    return validated


def _is_generic_placeholder(value: str) -> bool:
    return value.casefold().strip(" .,!?;:") in _GENERIC_PLACEHOLDERS


def _has_unresolved_marker(value: str) -> bool:
    return bool(_UNRESOLVED_VALUE_PATTERN.search(value))


def _has_zero_or_negated_budget(value: str) -> bool:
    lowered = value.casefold()
    if re.search(r"\b(?:no|zero|none|without)\s+budget\b", lowered):
        return True
    if re.fullmatch(r"[$€£¥₹]?\s*0+(?:\.0+)?\s*(?:usd|eur|gbp|inr|dollars?|rupees?)?", lowered):
        return True
    return False


def _evaluate_field_signal(
    field_name: str,
    value: str,
) -> tuple[bool, str]:
    """Return ``(qualifies, reason)`` for a single evidence-backed field value."""
    normalized = normalize_whitespace(value)
    if len(normalized) > LEAD_FIELD_MAX_LENGTHS[field_name]:
        return False, "value_exceeds_max_length"

    if field_name == "contact_email":
        if _is_generic_placeholder(normalized):
            return False, "placeholder_or_non_specific_value"
        if not is_valid_email_format(normalized):
            return False, "invalid_email_format"
        return True, "explicit_valid_email_with_evidence"

    if field_name == "contact_phone":
        if _is_generic_placeholder(normalized):
            return False, "placeholder_or_non_specific_value"
        if not is_valid_phone_syntax(normalized):
            return False, "invalid_phone_syntax"
        return True, "explicit_valid_phone_with_evidence"

    if field_name == "budget":
        if _has_zero_or_negated_budget(normalized):
            return False, "zero_or_negated_budget"
        if _has_unresolved_marker(normalized):
            return False, "unresolved_or_conditional_budget"
        if _is_generic_placeholder(normalized):
            return False, "placeholder_or_non_specific_value"
        if not _CONCRETE_BUDGET_PATTERN.search(normalized):
            return False, "budget_lacks_explicit_amount"
        return True, "explicit_concrete_budget_with_evidence"

    if field_name == "timeline":
        if _has_unresolved_marker(normalized):
            return False, "unresolved_or_conditional_timeline"
        if not _CONCRETE_TIMELINE_PATTERN.search(normalized):
            return False, "timeline_lacks_explicit_timeframe"
        if _is_generic_placeholder(normalized):
            return False, "placeholder_or_non_specific_value"
        return True, "explicit_concrete_timeline_with_evidence"

    if _is_generic_placeholder(normalized):
        return False, "placeholder_or_non_specific_value"

    if field_name == "interest":
        if _has_unresolved_marker(normalized):
            return False, "unresolved_or_conditional_interest"
        if len(normalized) < 2:
            return False, "interest_too_short"
        return True, "explicit_stated_interest_with_evidence"

    if field_name == "company":
        if len(normalized) < 2:
            return False, "company_too_short"
        return True, "explicit_company_with_evidence"

    if field_name == "contact_name":
        if len(normalized) < 2:
            return False, "contact_name_too_short"
        return True, "explicit_contact_name_with_evidence"

    return False, "unsupported_field"


def score_lead_qualification(
    extraction: LeadExtractionResult,
    *,
    weights: Mapping[str, float | int] | None = None,
    rubric_version: str = QUALIFICATION_RUBRIC_VERSION,
) -> LeadQualificationResult:
    """Compute a deterministic 0-100 qualification score from validated extraction.

    Missing, rejected, unsupported, or unresolved values never receive credit.
    ``LeadStatus`` is never modified by this function.
    """
    validated_weights = validate_qualification_weights(
        DEFAULT_QUALIFICATION_WEIGHTS if weights is None else weights
    )
    if not isinstance(rubric_version, str) or not rubric_version.strip():
        raise ValueError("rubric_version must not be blank.")

    breakdown: dict[str, SignalContribution] = {}
    qualified_signals: list[str] = []
    missing_signals: list[str] = []
    unqualified_or_rejected: list[str] = []
    notes: list[str] = []

    extraction_failed = extraction.status != "success"
    if extraction_failed:
        notes.append("Extraction status is 'failed'; all qualification signals scored 0.")

    for name in LEAD_FIELD_NAMES:
        max_points = validated_weights[name]
        raw_value = getattr(extraction.fields, name)
        normalized_value = (
            normalize_whitespace(raw_value)
            if isinstance(raw_value, str) and normalize_whitespace(raw_value)
            else None
        )
        raw_evidence = extraction.evidence.get(name)
        evidence = (
            normalize_whitespace(raw_evidence)
            if isinstance(raw_evidence, str) and normalize_whitespace(raw_evidence)
            else None
        )
        rejection_reason = extraction.rejected_fields.get(name)

        if extraction_failed:
            breakdown[name] = SignalContribution(
                field=name,
                status="extraction_failed",
                points_awarded=0.0,
                max_points=max_points,
                value_present=normalized_value is not None,
                evidence=None,
                reason="extraction_failed",
            )
            missing_signals.append(name)
            continue

        if rejection_reason:
            safe_reason = normalize_whitespace(str(rejection_reason))
            breakdown[name] = SignalContribution(
                field=name,
                status="rejected",
                provenance="rejected",
                points_awarded=0.0,
                max_points=max_points,
                value_present=False,
                evidence=None,
                reason=safe_reason,
            )
            unqualified_or_rejected.append(name)
            notes.append(f"{name}: rejected by validation ({safe_reason}).")
            continue

        if normalized_value is None:
            breakdown[name] = SignalContribution(
                field=name,
                status="missing",
                points_awarded=0.0,
                max_points=max_points,
                value_present=False,
                evidence=None,
                reason="field_missing",
            )
            missing_signals.append(name)
            continue

        if evidence is None:
            breakdown[name] = SignalContribution(
                field=name,
                status="missing_evidence",
                points_awarded=0.0,
                max_points=max_points,
                value_present=True,
                evidence=None,
                reason="missing_supporting_evidence",
            )
            unqualified_or_rejected.append(name)
            notes.append(
                f"{name}: value present without verified evidence; scored 0."
            )
            continue

        qualifies, reason = _evaluate_field_signal(name, normalized_value)
        if not qualifies:
            breakdown[name] = SignalContribution(
                field=name,
                status="unqualified_value",
                points_awarded=0.0,
                max_points=max_points,
                value_present=True,
                evidence=evidence,
                reason=reason,
            )
            unqualified_or_rejected.append(name)
            notes.append(f"{name}: did not qualify ({reason}).")
            continue

        breakdown[name] = SignalContribution(
            field=name,
            status="awarded",
            provenance="conversation_extracted",
            points_awarded=max_points,
            max_points=max_points,
            value_present=True,
            evidence=evidence,
            reason=reason,
        )
        qualified_signals.append(name)

    score = round(sum(item.points_awarded for item in breakdown.values()), 6)
    score = max(0.0, min(100.0, score))

    return LeadQualificationResult(
        qualification_score=score,
        rubric_version=rubric_version.strip(),
        breakdown=breakdown,
        qualified_signals=qualified_signals,
        missing_signals=missing_signals,
        unqualified_or_rejected_signals=unqualified_or_rejected,
        notes=notes,
        auto_qualified=False,
        disclaimer=QUALIFICATION_DISCLAIMER,
    )


def _provenance_map_from_qualification(
    qualification: LeadQualificationResult,
) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    for name in LEAD_FIELD_NAMES:
        sig = qualification.breakdown[name]
        result[name] = {
            "provenance": sig.provenance,
            "evidence": sig.evidence,
            "verified_by": sig.verified_by,
            "verified_at": sig.verified_at,
            "reason": sig.reason,
        }
    return result


def build_persisted_scoring_payload(
    completeness: LeadDataCompletenessResult,
    qualification: LeadQualificationResult,
    *,
    field_provenance: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Serialize completeness and qualification separately for ``Lead.scoring_breakdown``.

    ``Lead.lead_score`` stores ``qualification.qualification_score``. The
    completeness score is stored strictly inside ``completeness`` and is never
    conflated with qualification.
    """
    return {
        "lead_score_source": "qualification",
        "completeness": completeness.model_dump(mode="json"),
        "qualification": qualification.model_dump(mode="json"),
        "field_provenance": (
            _provenance_map_from_qualification(qualification)
            if field_provenance is None
            else field_provenance
        ),
        "disclaimer": QUALIFICATION_DISCLAIMER,
    }


def recalculate_lead_scoring_with_provenance(
    *,
    existing_scoring_breakdown: Mapping[str, Any] | None,
    updated_fields: LeadFields,
    source: str | None,
    edited_field_names: set[str],
    actor_id: str,
    verified_at: datetime | None = None,
    weights: Mapping[str, float | int] | None = None,
    rubric_version: str = QUALIFICATION_RUBRIC_VERSION,
) -> tuple[LeadDataCompletenessResult, LeadQualificationResult, dict[str, Any]]:
    """Recalculate completeness and qualification after explicit operator edits.

    Provenance rules:
    - Edited non-empty fields become ``manually_verified`` with ``evidence=None``
      (never fabricating a conversation transcript quotation), recording
      ``verified_by`` and ``verified_at``.
    - Edited empty/cleared fields become ``missing`` with 0 points.
    - Untouched fields retain their original provenance (conversation-extracted
      with exact quote, previously manually verified, rejected, or missing).
    - Both scores stay strictly separate and ``auto_qualified`` stays ``False``.
    """
    validated_weights = validate_qualification_weights(
        DEFAULT_QUALIFICATION_WEIGHTS if weights is None else weights
    )
    timestamp = (verified_at or datetime.now(timezone.utc)).isoformat()
    existing_payload = dict(existing_scoring_breakdown or {})
    existing_qual = existing_payload.get("qualification")
    existing_breakdown = (
        existing_qual.get("breakdown", {}) if isinstance(existing_qual, dict) else {}
    )
    existing_prov = (
        existing_payload.get("field_provenance", {})
        if isinstance(existing_payload.get("field_provenance"), dict)
        else {}
    )

    breakdown: dict[str, SignalContribution] = {}
    qualified_signals: list[str] = []
    missing_signals: list[str] = []
    unqualified_or_rejected: list[str] = []
    notes: list[str] = []
    new_provenance: dict[str, dict[str, Any]] = {}

    for name in LEAD_FIELD_NAMES:
        max_points = validated_weights[name]
        raw_val = getattr(updated_fields, name)
        normalized_val = (
            normalize_whitespace(raw_val)
            if isinstance(raw_val, str) and normalize_whitespace(raw_val)
            else None
        )

        prior_meta = existing_prov.get(name) if isinstance(existing_prov.get(name), dict) else {}
        prior_sig = (
            existing_breakdown.get(name)
            if isinstance(existing_breakdown.get(name), dict)
            else {}
        )

        if name in edited_field_names:
            if normalized_val is None:
                sig = SignalContribution(
                    field=name,
                    status="missing",
                    provenance="missing",
                    points_awarded=0.0,
                    max_points=max_points,
                    value_present=False,
                    evidence=None,
                    verified_by=None,
                    verified_at=None,
                    reason="field_missing",
                )
                missing_signals.append(name)
            else:
                qualifies, reason = _evaluate_field_signal(name, normalized_val)
                if qualifies:
                    manual_reason = reason.replace("_with_evidence", "_manually_verified")
                    sig = SignalContribution(
                        field=name,
                        status="awarded",
                        provenance="manually_verified",
                        points_awarded=max_points,
                        max_points=max_points,
                        value_present=True,
                        evidence=None,
                        verified_by=actor_id,
                        verified_at=timestamp,
                        reason=manual_reason,
                    )
                    qualified_signals.append(name)
                    notes.append(f"{name}: manually verified by {actor_id}.")
                else:
                    sig = SignalContribution(
                        field=name,
                        status="unqualified_value",
                        provenance="manually_verified",
                        points_awarded=0.0,
                        max_points=max_points,
                        value_present=True,
                        evidence=None,
                        verified_by=actor_id,
                        verified_at=timestamp,
                        reason=reason,
                    )
                    unqualified_or_rejected.append(name)
                    notes.append(
                        f"{name}: manually entered value did not qualify ({reason})."
                    )
        else:
            prior_status = str(prior_sig.get("status") or "")
            prior_provenance = str(
                prior_meta.get("provenance")
                or prior_sig.get("provenance")
                or (
                    "conversation_extracted"
                    if prior_status == "awarded"
                    else "rejected"
                    if prior_status == "rejected"
                    else "missing"
                )
            )
            prior_evidence = prior_meta.get("evidence", prior_sig.get("evidence"))
            prior_verified_by = prior_meta.get("verified_by", prior_sig.get("verified_by"))
            prior_verified_at = prior_meta.get("verified_at", prior_sig.get("verified_at"))
            prior_reason = str(prior_meta.get("reason") or prior_sig.get("reason") or "")

            if prior_provenance == "rejected" and normalized_val is None:
                sig = SignalContribution(
                    field=name,
                    status="rejected",
                    provenance="rejected",
                    points_awarded=0.0,
                    max_points=max_points,
                    value_present=False,
                    evidence=None,
                    reason=prior_reason or "rejected_by_validation",
                )
                unqualified_or_rejected.append(name)
                notes.append(f"{name}: rejected by validation ({sig.reason}).")
            elif normalized_val is None:
                sig = SignalContribution(
                    field=name,
                    status="missing",
                    provenance="missing",
                    points_awarded=0.0,
                    max_points=max_points,
                    value_present=False,
                    evidence=None,
                    reason="field_missing",
                )
                missing_signals.append(name)
            elif prior_provenance == "manually_verified":
                qualifies, reason = _evaluate_field_signal(name, normalized_val)
                if qualifies:
                    manual_reason = reason.replace("_with_evidence", "_manually_verified")
                    sig = SignalContribution(
                        field=name,
                        status="awarded",
                        provenance="manually_verified",
                        points_awarded=max_points,
                        max_points=max_points,
                        value_present=True,
                        evidence=None,
                        verified_by=str(prior_verified_by) if prior_verified_by else None,
                        verified_at=str(prior_verified_at) if prior_verified_at else None,
                        reason=manual_reason,
                    )
                    qualified_signals.append(name)
                else:
                    sig = SignalContribution(
                        field=name,
                        status="unqualified_value",
                        provenance="manually_verified",
                        points_awarded=0.0,
                        max_points=max_points,
                        value_present=True,
                        evidence=None,
                        verified_by=str(prior_verified_by) if prior_verified_by else None,
                        verified_at=str(prior_verified_at) if prior_verified_at else None,
                        reason=reason,
                    )
                    unqualified_or_rejected.append(name)
                    notes.append(
                        f"{name}: manually entered value did not qualify ({reason})."
                    )
            elif isinstance(prior_evidence, str) and normalize_whitespace(prior_evidence):
                clean_ev = normalize_whitespace(prior_evidence)
                qualifies, reason = _evaluate_field_signal(name, normalized_val)
                if qualifies:
                    sig = SignalContribution(
                        field=name,
                        status="awarded",
                        provenance="conversation_extracted",
                        points_awarded=max_points,
                        max_points=max_points,
                        value_present=True,
                        evidence=clean_ev,
                        reason=reason,
                    )
                    qualified_signals.append(name)
                else:
                    sig = SignalContribution(
                        field=name,
                        status="unqualified_value",
                        provenance="missing",
                        points_awarded=0.0,
                        max_points=max_points,
                        value_present=True,
                        evidence=clean_ev,
                        reason=reason,
                    )
                    unqualified_or_rejected.append(name)
                    notes.append(f"{name}: did not qualify ({reason}).")
            else:
                sig = SignalContribution(
                    field=name,
                    status="missing_evidence",
                    provenance="missing",
                    points_awarded=0.0,
                    max_points=max_points,
                    value_present=True,
                    evidence=None,
                    reason="missing_supporting_evidence",
                )
                unqualified_or_rejected.append(name)
                notes.append(
                    f"{name}: value present without verified evidence; scored 0."
                )

        breakdown[name] = sig
        new_provenance[name] = {
            "provenance": sig.provenance,
            "evidence": sig.evidence,
            "verified_by": sig.verified_by,
            "verified_at": sig.verified_at,
            "reason": sig.reason,
        }

    score = round(sum(item.points_awarded for item in breakdown.values()), 6)
    score = max(0.0, min(100.0, score))

    qualification = LeadQualificationResult(
        qualification_score=score,
        rubric_version=rubric_version.strip(),
        breakdown=breakdown,
        qualified_signals=qualified_signals,
        missing_signals=missing_signals,
        unqualified_or_rejected_signals=unqualified_or_rejected,
        notes=notes,
        auto_qualified=False,
        disclaimer=QUALIFICATION_DISCLAIMER,
    )
    completeness = score_lead_data_completeness(updated_fields, source=source)
    payload = build_persisted_scoring_payload(
        completeness,
        qualification,
        field_provenance=new_provenance,
    )
    return completeness, qualification, payload
