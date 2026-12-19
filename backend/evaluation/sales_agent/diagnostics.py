"""Evaluation-only raw response inspection, grounding, and failure classification.

Nothing in this module modifies production extraction or shared LLM behavior.
Raw completion text and exception messages stay strictly in memory and are never
returned as report strings.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

from openai import (
    APIConnectionError,
    APIError,
    APIStatusError,
    APITimeoutError,
    AuthenticationError,
    PermissionDeniedError,
    RateLimitError,
)
from pydantic import ValidationError

from app.agents.sales_agent import extraction as sales_extraction
from app.agents.sales_agent.schemas import (
    LEAD_FIELD_NAMES,
    LeadExtractionResponse,
    LeadFields,
    normalize_whitespace,
)

API_FAILURE_CATEGORIES: tuple[str, ...] = (
    "authentication_authorization",
    "rate_limiting",
    "timeout",
    "connection_network",
    "provider_server_failure",
    "unexpected_application_failure",
)

EXTRACTION_ERROR_CATEGORIES: tuple[str, ...] = (
    "empty_response",
    "malformed_json",
    "schema_validation_failure",
)

ALL_FAILURE_CATEGORIES: tuple[str, ...] = (
    *API_FAILURE_CATEGORIES,
    *EXTRACTION_ERROR_CATEGORIES,
)

_ALLOWED_CANDIDATE_KEYS = frozenset({"value", "evidence"})
_STATUS_CODE_RE = re.compile(r"\b(401|403|429|5\d\d)\b")


def _empty_fields() -> dict[str, str | None]:
    return {field: None for field in LEAD_FIELD_NAMES}


def _reject_json_constant(token: str) -> None:
    raise ValueError(f"Non-standard JSON constant disallowed: {token}")


@dataclass(frozen=True)
class RawResponseInspection:
    """In-memory structural and schema audit of one raw model response."""

    empty_response: bool
    malformed_json: bool
    strict_json_valid: bool
    json_object_valid: bool
    unexpected_structure: bool
    schema_valid: bool
    all_seven_keys_present: bool
    raw_fields: dict[str, str | None]
    raw_evidence: dict[str, str | None]
    failure_category: str | None


def inspect_raw_response(content: object) -> RawResponseInspection:
    """Evaluate raw model content independently before deterministic validation.

    Strict JSON validity, JSON object validity, unexpected structure, and
    production Pydantic schema validity are measured as separate booleans.
    """
    if not isinstance(content, str) or not content.strip():
        return RawResponseInspection(
            empty_response=True,
            malformed_json=False,
            strict_json_valid=False,
            json_object_valid=False,
            unexpected_structure=False,
            schema_valid=False,
            all_seven_keys_present=False,
            raw_fields=_empty_fields(),
            raw_evidence={},
            failure_category="empty_response",
        )

    try:
        payload = json.loads(content, parse_constant=_reject_json_constant)
    except (json.JSONDecodeError, TypeError, ValueError):
        return RawResponseInspection(
            empty_response=False,
            malformed_json=True,
            strict_json_valid=False,
            json_object_valid=False,
            unexpected_structure=False,
            schema_valid=False,
            all_seven_keys_present=False,
            raw_fields=_empty_fields(),
            raw_evidence={},
            failure_category="malformed_json",
        )

    if not isinstance(payload, dict):
        return RawResponseInspection(
            empty_response=False,
            malformed_json=False,
            strict_json_valid=True,
            json_object_valid=False,
            unexpected_structure=True,
            schema_valid=False,
            all_seven_keys_present=False,
            raw_fields=_empty_fields(),
            raw_evidence={},
            failure_category="schema_validation_failure",
        )

    unexpected_structure = False
    if set(payload.keys()) - set(LEAD_FIELD_NAMES):
        unexpected_structure = True
    for key, value in payload.items():
        if key not in LEAD_FIELD_NAMES:
            continue
        if value is None:
            continue
        if not isinstance(value, dict):
            unexpected_structure = True
            continue
        if set(value.keys()) - _ALLOWED_CANDIDATE_KEYS:
            unexpected_structure = True
        for sub_key in ("value", "evidence"):
            sub_val = value.get(sub_key)
            if sub_val is not None and not isinstance(sub_val, str):
                unexpected_structure = True

    all_seven = set(payload.keys()) == set(LEAD_FIELD_NAMES)

    if unexpected_structure:
        return RawResponseInspection(
            empty_response=False,
            malformed_json=False,
            strict_json_valid=True,
            json_object_valid=True,
            unexpected_structure=True,
            schema_valid=False,
            all_seven_keys_present=all_seven,
            raw_fields=_empty_fields(),
            raw_evidence={},
            failure_category="schema_validation_failure",
        )

    try:
        response_model = LeadExtractionResponse.model_validate(payload)
        raw_values: dict[str, str | None] = {}
        raw_evidence: dict[str, str | None] = {}
        for field in LEAD_FIELD_NAMES:
            candidate = getattr(response_model, field)
            if candidate is None or candidate.value is None:
                raw_values[field] = None
                continue
            raw_values[field] = candidate.value
            ev = candidate.evidence
            raw_evidence[field] = (
                normalize_whitespace(ev) if isinstance(ev, str) and normalize_whitespace(ev) else None
            )
        normalized = LeadFields.model_validate(raw_values)
    except ValidationError:
        return RawResponseInspection(
            empty_response=False,
            malformed_json=False,
            strict_json_valid=True,
            json_object_valid=True,
            unexpected_structure=False,
            schema_valid=False,
            all_seven_keys_present=all_seven,
            raw_fields=_empty_fields(),
            raw_evidence={},
            failure_category="schema_validation_failure",
        )

    raw_fields = {field: getattr(normalized, field) for field in LEAD_FIELD_NAMES}
    filtered_evidence = {
        field: raw_evidence.get(field)
        for field in LEAD_FIELD_NAMES
        if raw_fields[field] is not None
    }
    return RawResponseInspection(
        empty_response=False,
        malformed_json=False,
        strict_json_valid=True,
        json_object_valid=True,
        unexpected_structure=False,
        schema_valid=True,
        all_seven_keys_present=all_seven,
        raw_fields=raw_fields,
        raw_evidence=filtered_evidence,
        failure_category=None,
    )


def classify_llm_exception(exc: BaseException) -> str:
    """Map an exception from the LLM/agent call to one canonical failure label.

    Inspects exception types and the cause chain first, falling back to narrow
    keyword matching when a wrapper erased the underlying SDK exception. Raw
    error messages are never returned or persisted.
    """
    chain: list[BaseException] = []
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen and len(chain) < 8:
        seen.add(id(current))
        chain.append(current)
        current = current.__cause__ if current.__cause__ is not None else current.__context__

    for item in chain:
        if isinstance(item, (AuthenticationError, PermissionDeniedError)):
            return "authentication_authorization"
        if isinstance(item, RateLimitError):
            return "rate_limiting"
        if isinstance(item, (APITimeoutError, TimeoutError)):
            return "timeout"
        if isinstance(item, (APIConnectionError, ConnectionError)):
            return "connection_network"
        if isinstance(item, APIStatusError):
            status = getattr(item, "status_code", None)
            if status in (401, 403):
                return "authentication_authorization"
            if status == 429:
                return "rate_limiting"
            return "provider_server_failure"
        if isinstance(item, APIError):
            return "provider_server_failure"

    # Message fallback for wrapped RuntimeError/ValueError instances (e.g.
    # app.core.llm.generate_response drops __cause__ for AuthenticationError).
    for item in chain:
        msg = str(item).casefold()
        if isinstance(item, ValueError):
            if "empty final content" in msg or ("empty" in msg and "content" in msg):
                return "empty_response"
            if "nvidia_api_key" in msg and "missing" in msg:
                return "authentication_authorization"
        if "authentication failed" in msg or "unauthorized" in msg or "forbidden" in msg:
            return "authentication_authorization"
        if "invalid api key" in msg or "invalid_api_key" in msg:
            return "authentication_authorization"
        if "nvidia_api_key" in msg and "missing" in msg:
            return "authentication_authorization"
        if "rate limit" in msg or "too many requests" in msg:
            return "rate_limiting"
        if "timed out" in msg or "timeout" in msg:
            return "timeout"
        if "connection" in msg or "network" in msg or "dns" in msg or "unreachable" in msg:
            return "connection_network"
        if "empty final content" in msg:
            return "empty_response"
        if "nvidia api error" in msg or "internal server error" in msg or "bad gateway" in msg or "service unavailable" in msg:
            return "provider_server_failure"
        status_match = _STATUS_CODE_RE.search(msg)
        if status_match:
            code = int(status_match.group(1))
            if code in (401, 403):
                return "authentication_authorization"
            if code == 429:
                return "rate_limiting"
            if code >= 500:
                return "provider_server_failure"

    return "unexpected_application_failure"


def is_value_grounded(
    field_name: str,
    value: str,
    evidence: str | None,
    query_text: str,
) -> bool:
    """Return True when ``evidence`` comes from ``query_text`` and contains ``value``.

    Checks lexical evidence grounding only (not semantic assertion safety),
    using production containment helpers without modifying them.
    """
    if not evidence or not isinstance(evidence, str):
        return False
    norm_evidence = normalize_whitespace(evidence)
    norm_query = normalize_whitespace(query_text)
    if not norm_evidence or norm_evidence.casefold() not in norm_query.casefold():
        return False
    if field_name == "contact_email":
        return sales_extraction._contains_complete_email(value, norm_evidence)
    if field_name == "contact_phone":
        return sales_extraction._contains_complete_phone(value, norm_evidence)
    if field_name in {"contact_name", "company"}:
        return sales_extraction._contains_complete_entity_tokens(value, norm_evidence)
    return sales_extraction._contains_complete_token_sequence(value, norm_evidence)


def count_evidence_grounding(
    fields: dict[str, str | None],
    evidence_map: dict[str, str | None],
    query_text: str,
) -> tuple[int, int]:
    """Return ``(grounded_count, proposed_non_null_count)`` for one case."""
    grounded = 0
    proposed = 0
    for field in LEAD_FIELD_NAMES:
        value = fields.get(field)
        if value is None:
            continue
        proposed += 1
        if is_value_grounded(field, value, evidence_map.get(field), query_text):
            grounded += 1
    return grounded, proposed


def _safe_int(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value if value >= 0 else None


def _safe_float(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if value >= 0 else None


def extract_provider_usage(response: object) -> dict[str, Any] | None:
    """Return actual provider-reported token usage and cost, or None if absent.

    Never estimates token usage from text length and never fabricates cost.
    """
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None
    cost_usd: float | None = None

    usage_meta = getattr(response, "usage_metadata", None)
    if isinstance(usage_meta, dict):
        prompt_tokens = _safe_int(usage_meta.get("input_tokens"))
        completion_tokens = _safe_int(usage_meta.get("output_tokens"))
        total_tokens = _safe_int(usage_meta.get("total_tokens"))

    response_meta = getattr(response, "response_metadata", None)
    if isinstance(response_meta, dict):
        token_usage = response_meta.get("token_usage") or response_meta.get("usage")
        if isinstance(token_usage, dict):
            if prompt_tokens is None:
                prompt_tokens = _safe_int(
                    token_usage.get("prompt_tokens", token_usage.get("input_tokens"))
                )
            if completion_tokens is None:
                completion_tokens = _safe_int(
                    token_usage.get(
                        "completion_tokens", token_usage.get("output_tokens")
                    )
                )
            if total_tokens is None:
                total_tokens = _safe_int(token_usage.get("total_tokens"))
        raw_cost = response_meta.get("cost_usd", response_meta.get("total_cost_usd"))
        cost_usd = _safe_float(raw_cost)

    if (
        prompt_tokens is None
        and completion_tokens is None
        and total_tokens is None
        and cost_usd is None
    ):
        return None

    return {
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "total_tokens": total_tokens,
        "cost_usd": cost_usd,
    }
