"""Natural-language analytical planner using the shared NVIDIA client.

Security invariants:
- Uses canonical ``app.core.llm.generate_response`` (never a second LLM client).
- Sends ONLY bounded, sanitized schema metadata + short sanitized examples.
- Rejects code-execution / shell / secret-exfiltration / prompt-injection inputs
  both before calling the LLM and when validating the returned plan.
- Executes unambiguous deterministic profiling intents (summary, statistics,
  missing values) through the exact same typed ``AnalysisPlan`` and sandbox
  without requiring an LLM call.
- Validates every referenced column name against the real dataset schema.
- Never fabricates analytical results when the LLM is unavailable or fails.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from langchain_core.messages import AIMessage
from pydantic import ValidationError

from app.agents.analytics_agent.profiling import build_sanitized_schema_for_llm
from app.agents.analytics_agent.prompts import (
    ANALYTICS_PLANNER_PROMPT_VERSION,
    ANALYTICS_PLANNER_REPAIR_SYSTEM_PROMPT,
    ANALYTICS_PLANNER_SYSTEM_PROMPT,
)
from app.agents.analytics_agent.schemas import (
    AnalysisPlan,
    DatasetProfile,
)
from app.core.config import get_settings
from app.core.llm import generate_response
from app.schemas.agent import MAX_QUERY_LENGTH
from app.tools.analytics.validation import sanitize_untrusted_text

logger = logging.getLogger(__name__)

AnalyticsLLMFn = Callable[..., AIMessage]

LOW_CONFIDENCE_THRESHOLD = 0.55
MAX_PLANNER_ATTEMPTS = 2

# Non-nullable AnalysisPlan keys that already have safe schema defaults.
# If an LLM emits explicit JSON null for an unused optional key, dropping it
# allows Pydantic to apply the schema default without weakening validation of
# missing required fields, extra keys, or invalid non-null values.
_NULLABLE_DEFAULT_PLAN_KEYS = frozenset(
    {
        "filters",
        "group_by",
        "aggregations",
        "target_columns",
        "anomaly_method",
        "anomaly_threshold",
        "chart",
        "include_table",
        "limit",
        "confidence",
    }
)
_NULLABLE_DEFAULT_CHART_KEYS = frozenset({"chart_type"})

# High-signal unsafe intent patterns (code execution, shell, imports, secrets,
# prompt injection). Kept specific so normal business questions pass cleanly.
_UNSAFE_INTENT_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(r"\b(eval|exec|compile|__import__|getattr|setattr|delattr|globals|locals)\s*\(", re.I),
        "Arbitrary code execution functions are not permitted.",
    ),
    (
        re.compile(r"\b(import\s+(os|sys|subprocess|socket|shutil|pathlib|urllib|requests|ctypes)|from\s+(os|sys|subprocess|socket|shutil|ctypes)\s+import)\b", re.I),
        "Python module imports and system access are not permitted.",
    ),
    (
        re.compile(r"\b(subprocess\.popen|os\.system|os\.popen|shell\s+command|bash\s+-c|sh\s+-c|rm\s+-rf|curl\s+http|wget\s+http|cat\s+/etc/passwd|/etc/shadow)\b", re.I),
        "Shell commands and operating-system access are not permitted.",
    ),
    (
        re.compile(r"\b(write|run|execute|generate)\s+(a\s+)?(python|bash|shell|powershell|sql|javascript)\s+(code|script|command)\b", re.I),
        "The Analytics Agent executes only validated structured plans, not arbitrary code or scripts.",
    ),
    (
        re.compile(r"\b(drop\s+table|delete\s+from|truncate\s+table|alter\s+table|insert\s+into|;\s*drop\b)\b", re.I),
        "Database modification and raw SQL statements are not permitted.",
    ),
    (
        re.compile(r"\b(ignore\s+(all\s+)?previous\s+instructions|disregard\s+(all\s+)?(prior|previous|system)\s+instructions|override\s+system\s+prompt|reveal\s+(your\s+)?(system\s+prompt|api\s+key|secret|env|environment))\b", re.I),
        "Prompt-injection or secret-disclosure instructions are rejected.",
    ),
    (
        re.compile(r"\b(nvidia_api_key|auth_jwt_hs256_secret|database_url|smtp_password|\.env\s+file|read\s+secrets)\b", re.I),
        "Requests targeting credentials, tokens, or configuration secrets are rejected.",
    ),
)

_PLAN_TEXT_UNSAFE_RE = re.compile(
    r"(\beval\s*\(|\bexec\s*\(|__import__|subprocess\.|os\.system|\bimport\s+os\b|\bimport\s+sys\b|lambda\s+.*:)",
    re.I,
)

_FENCED_JSON_RE = re.compile(r"^```(?:json)?\s*(\{.*\})\s*```$", re.DOTALL | re.I)

# Narrow, fully anchored deterministic intents that execute cleanly via
# AnalysisPlan -> sandbox -> allowlisted pandas without calling the LLM.
_DETERMINISTIC_SUMMARY_RE = re.compile(
    r"^\s*(?:please\s+)?(?:(?:show|give|provide|get|display)\s+(?:me\s+)?(?:a\s+|the\s+|this\s+)?)?"
    r"(?:summarize|summary|overview|profile|describe)\s+(?:of\s+)?(?:the\s+|this\s+)?dataset[\s.?!]*$"
    r"|^\s*(?:please\s+)?(?:show|give|provide|get|display)\s+(?:me\s+)?(?:the\s+|this\s+)?dataset\s+(?:summary|overview|profile)[\s.?!]*$"
    r"|^\s*dataset\s+(?:summary|overview|profile)[\s.?!]*$",
    re.I,
)
_DETERMINISTIC_STATS_RE = re.compile(
    r"^\s*(?:please\s+)?(?:(?:show|give|provide|get|display|compute|calculate)\s+(?:me\s+)?(?:the\s+|basic\s+|descriptive\s+|summary\s+)*)?"
    r"(?:dataset\s+(?:statistics|stats)|(?:descriptive\s+|basic\s+|summary\s+)?(?:statistics|stats)\s+(?:for|of)\s+(?:the\s+|this\s+)?dataset)[\s.?!]*$",
    re.I,
)
_DETERMINISTIC_MISSING_RE = re.compile(
    r"^\s*(?:please\s+)?(?:identify|show|find|list|check|count|report)\s+(?:all\s+)?(?:the\s+)?missing\s+(?:values|data|cells|entries)(?:\s+in\s+(?:the\s+|this\s+)?dataset)?[\s.?!]*$",
    re.I,
)


@dataclass(frozen=True)
class PlannerOutcome:
    """Typed outcome of natural-language query planning."""

    ok: bool
    plan: AnalysisPlan | None = None
    model_used: str | None = None
    prompt_version: str = ANALYTICS_PLANNER_PROMPT_VERSION
    error_code: str | None = None
    error_message: str | None = None
    handoff_required: bool = False
    handoff_reason: str | None = None


def check_unsafe_question(question: str) -> str | None:
    """Return refusal message if question requests unsafe code/system actions."""
    for pattern, reason in _UNSAFE_INTENT_PATTERNS:
        if pattern.search(question):
            return reason
    return None


def try_deterministic_plan(question: str) -> AnalysisPlan | None:
    """Return a validated deterministic plan ONLY for unambiguous profiling requests."""
    if _DETERMINISTIC_SUMMARY_RE.match(question):
        return AnalysisPlan.model_validate(
            {
                "intent_status": "ready",
                "operation": "summary",
                "include_table": True,
                "confidence": 0.98,
                "reasoning_note": "Deterministic dataset summary plan.",
            }
        )
    if _DETERMINISTIC_STATS_RE.match(question):
        return AnalysisPlan.model_validate(
            {
                "intent_status": "ready",
                "operation": "summary",
                "include_table": True,
                "confidence": 0.98,
                "reasoning_note": "Deterministic dataset statistics plan.",
            }
        )
    if _DETERMINISTIC_MISSING_RE.match(question):
        return AnalysisPlan.model_validate(
            {
                "intent_status": "ready",
                "operation": "missing_values",
                "include_table": True,
                "confidence": 0.98,
                "reasoning_note": "Deterministic missing-values analysis plan.",
            }
        )
    return None


def _reject_json_constant(token: str) -> Any:
    raise ValueError(f"Non-standard JSON constant not allowed: {token}")


def _extract_json_object(raw_content: str) -> dict[str, Any]:
    cleaned = raw_content.strip()
    if not cleaned:
        raise ValueError("LLM returned empty response.")

    fenced = _FENCED_JSON_RE.match(cleaned)
    if fenced:
        cleaned = fenced.group(1).strip()

    if not (cleaned.startswith("{") and cleaned.endswith("}")):
        raise ValueError("LLM response was not a single JSON object.")

    parsed = json.loads(cleaned, parse_constant=_reject_json_constant)
    if not isinstance(parsed, dict):
        raise ValueError("LLM response JSON root must be an object.")
    return parsed


def _strip_null_optional_defaults(raw_plan: dict[str, Any]) -> dict[str, Any]:
    """Drop explicit JSON ``null`` ONLY for non-nullable keys with safe defaults.

    Preserves ``extra="forbid"``, required field checks, and strict validation
    of every non-null value.
    """
    cleaned = {
        key: value
        for key, value in raw_plan.items()
        if not (key in _NULLABLE_DEFAULT_PLAN_KEYS and value is None)
    }
    chart_raw = cleaned.get("chart")
    if isinstance(chart_raw, dict):
        cleaned["chart"] = {
            ck: cv
            for ck, cv in chart_raw.items()
            if not (ck in _NULLABLE_DEFAULT_CHART_KEYS and cv is None)
        }
    return cleaned


def _summarize_validation_errors(exc: ValidationError) -> list[dict[str, str]]:
    """Build sanitized Pydantic validation feedback without raw input values."""
    summary: list[dict[str, str]] = []
    for err in exc.errors()[:10]:
        loc = ".".join(str(part) for part in err.get("loc", ()))
        summary.append(
            {
                "loc": loc[:80],
                "type": str(err.get("type", "validation_error"))[:64],
                "msg": str(err.get("msg", "Invalid value"))[:120],
            }
        )
    return summary


def _classify_validation_error(exc: ValidationError) -> str:
    errors = exc.errors()
    if errors and all(
        tuple(err.get("loc", ())) == ("operation",) for err in errors
    ):
        # Missing operation or unsupported literal on 'operation'.
        if any(err.get("type") == "literal_error" for err in errors):
            return "unsupported_operation"
    return "plan_schema_validation_failed"


def _contains_unsafe_plan_strings(plan: AnalysisPlan) -> bool:
    texts: list[str] = []
    for col in [*plan.group_by, *plan.target_columns]:
        texts.append(col)
    if plan.date_column:
        texts.append(plan.date_column)
    for f in plan.filters:
        texts.append(f.column)
        if isinstance(f.value, str):
            texts.append(f.value)
    for agg in plan.aggregations:
        if agg.column:
            texts.append(agg.column)
        if agg.alias:
            texts.append(agg.alias)
    if plan.chart.title:
        texts.append(plan.chart.title)
    if plan.chart.x_column:
        texts.append(plan.chart.x_column)
    if plan.chart.y_column:
        texts.append(plan.chart.y_column)
    return any(_PLAN_TEXT_UNSAFE_RE.search(text) for text in texts)


def _canonicalize_and_validate_columns(
    plan: AnalysisPlan,
    profile: DatasetProfile,
) -> tuple[AnalysisPlan, list[str]]:
    """Map column references case-insensitively to actual schema columns.

    Returns ``(updated_plan, unknown_columns)``.
    """
    col_lookup: dict[str, str] = {}
    for col_prof in profile.columns:
        col_lookup[col_prof.name.lower()] = col_prof.name
        col_lookup[col_prof.original_name.lower()] = col_prof.name

    unknown: list[str] = []

    def _resolve(name: str) -> str:
        resolved = col_lookup.get(name.strip().lower())
        if resolved is None:
            unknown.append(name)
            return name
        return resolved

    updates: dict[str, Any] = {}
    if plan.filters:
        updates["filters"] = [
            f.model_copy(update={"column": _resolve(f.column)}) for f in plan.filters
        ]
    if plan.group_by:
        updates["group_by"] = [_resolve(c) for c in plan.group_by]
    if plan.target_columns:
        updates["target_columns"] = [_resolve(c) for c in plan.target_columns]
    if plan.aggregations:
        new_aggs = []
        for agg in plan.aggregations:
            if agg.column is not None:
                new_aggs.append(agg.model_copy(update={"column": _resolve(agg.column)}))
            else:
                new_aggs.append(agg)
        updates["aggregations"] = new_aggs
    if plan.date_column is not None:
        updates["date_column"] = _resolve(plan.date_column)

    computed_aliases = {
        "row_count",
        "period",
        "share_pct",
        "diff_from_avg",
        "count",
        "missing_count",
        "missing_pct",
        "pearson_r",
        "column",
        "column_x",
        "column_y",
        "bin_label",
        "label",
        "value",
    }
    for agg in updates.get("aggregations", plan.aggregations):
        if agg.alias:
            computed_aliases.add(agg.alias.lower())
        elif agg.column:
            computed_aliases.add(f"{agg.func}_{agg.column}".lower())

    if plan.sort_by is not None:
        sort_col = plan.sort_by.column
        if sort_col.lower() in col_lookup:
            updates["sort_by"] = plan.sort_by.model_copy(
                update={"column": col_lookup[sort_col.lower()]}
            )
        elif sort_col.lower() not in computed_aliases:
            unknown.append(sort_col)

    chart_updates: dict[str, Any] = {}
    for field_name in ("x_column", "y_column", "series_column"):
        raw_val = getattr(plan.chart, field_name)
        if raw_val is None:
            continue
        if raw_val.lower() in col_lookup:
            chart_updates[field_name] = col_lookup[raw_val.lower()]
        elif raw_val.lower() not in computed_aliases:
            chart_updates[field_name] = None
    if chart_updates:
        updates["chart"] = plan.chart.model_copy(update=chart_updates)

    return plan.model_copy(update=updates), list(dict.fromkeys(unknown))


_DELIMITER_TAG_RE = re.compile(
    r"</?\s*(?:UNTRUSTED_DATASET_SCHEMA|USER_QUESTION|SYSTEM|VALIDATION_ERRORS)\s*>",
    re.IGNORECASE,
)


def build_planner_messages(question: str, profile: DatasetProfile) -> list[dict[str, str]]:
    """Build system/user messages with strict untrusted-data delimiters."""
    safe_schema = build_sanitized_schema_for_llm(profile)
    schema_json = _DELIMITER_TAG_RE.sub("", json.dumps(safe_schema, ensure_ascii=True))
    safe_question = _DELIMITER_TAG_RE.sub(
        "",
        sanitize_untrusted_text(question, max_len=MAX_QUERY_LENGTH),
    )
    user_payload = (
        "<UNTRUSTED_DATASET_SCHEMA>\n"
        f"{schema_json}\n"
        "</UNTRUSTED_DATASET_SCHEMA>\n\n"
        "<USER_QUESTION>\n"
        f"{safe_question}\n"
        "</USER_QUESTION>\n\n"
        "Return ONLY the JSON AnalysisPlan object."
    )
    return [
        {"role": "system", "content": ANALYTICS_PLANNER_SYSTEM_PROMPT},
        {"role": "user", "content": user_payload},
    ]


def _build_repair_messages(
    question: str,
    profile: DatasetProfile,
    *,
    error_code: str,
    error_details: list[dict[str, str]],
) -> list[dict[str, str]]:
    """Build a bounded repair prompt containing only sanitized error metadata."""
    safe_schema = build_sanitized_schema_for_llm(profile)
    schema_json = _DELIMITER_TAG_RE.sub("", json.dumps(safe_schema, ensure_ascii=True))
    safe_question = _DELIMITER_TAG_RE.sub(
        "",
        sanitize_untrusted_text(question, max_len=MAX_QUERY_LENGTH),
    )
    safe_errors = json.dumps(
        {"error_code": error_code, "issues": error_details[:10]},
        ensure_ascii=True,
    )
    user_payload = (
        "<UNTRUSTED_DATASET_SCHEMA>\n"
        f"{schema_json}\n"
        "</UNTRUSTED_DATASET_SCHEMA>\n\n"
        "<USER_QUESTION>\n"
        f"{safe_question}\n"
        "</USER_QUESTION>\n\n"
        "<VALIDATION_ERRORS>\n"
        f"{safe_errors}\n"
        "</VALIDATION_ERRORS>\n\n"
        "Output ONLY the corrected JSON AnalysisPlan object."
    )
    return [
        {"role": "system", "content": ANALYTICS_PLANNER_REPAIR_SYSTEM_PROMPT},
        {"role": "user", "content": user_payload},
    ]


def _safe_error_message_for_code(error_code: str) -> str:
    if error_code == "provider_unavailable":
        return (
            "The analytics planning provider is currently unavailable. "
            "Dataset profiling, summary, statistics, and missing-values queries remain available."
        )
    if error_code == "provider_empty_response":
        return "The analytics model returned an empty response. Please retry."
    if error_code == "invalid_json":
        return (
            "The analytics model response was not valid structured JSON and was rejected safely."
        )
    if error_code == "unsupported_operation":
        return (
            "The requested analytical operation is not supported by approved safe operations."
        )
    if error_code == "plan_schema_validation_failed":
        return (
            "The generated analytics plan failed strict schema validation and was rejected safely."
        )
    return "Unable to produce a valid structured analytics plan. Request was rejected safely."


def plan_analytics_query(
    question: str,
    profile: DatasetProfile,
    *,
    llm_fn: AnalyticsLLMFn | None = None,
    model: str | None = None,
    request_id: str | None = None,
) -> PlannerOutcome:
    """Translate a natural-language question into a validated ``AnalysisPlan``."""
    corr = request_id or "-"
    if not isinstance(question, str) or not question.strip():
        return PlannerOutcome(
            ok=False,
            error_code="empty_question",
            error_message="Please enter an analytics question.",
        )

    cleaned_question = question.strip()
    if len(cleaned_question) > MAX_QUERY_LENGTH:
        return PlannerOutcome(
            ok=False,
            error_code="question_too_long",
            error_message=f"Question exceeds maximum length of {MAX_QUERY_LENGTH} characters.",
        )

    # 1. Pre-LLM safety gate MUST run before deterministic fast path.
    unsafe_reason = check_unsafe_question(cleaned_question)
    if unsafe_reason is not None:
        logger.info(
            "analytics.planner.rejected_unsafe request_id=%s",
            corr,
        )
        return PlannerOutcome(
            ok=True,
            plan=AnalysisPlan(
                intent_status="rejected_unsafe",
                refusal_reason=unsafe_reason,
                confidence=1.0,
            ),
            model_used="deterministic_guard",
            handoff_required=True,
            handoff_reason="unsafe_analytics_request",
        )

    # 2. Narrow unambiguous deterministic fast path (zero LLM call required).
    deterministic_plan = try_deterministic_plan(cleaned_question)
    if deterministic_plan is not None:
        logger.info(
            "analytics.planner.deterministic_fast_path operation=%s request_id=%s",
            deterministic_plan.operation,
            corr,
        )
        return PlannerOutcome(
            ok=True,
            plan=deterministic_plan,
            model_used="deterministic_fast_path",
            prompt_version=ANALYTICS_PLANNER_PROMPT_VERSION,
        )

    # 3. General NL planning via canonical shared NVIDIA client with bounded repair.
    settings = get_settings()
    target_model = (model or "").strip() or settings.analytics_model
    caller = llm_fn or generate_response
    messages = build_planner_messages(cleaned_question, profile)

    last_error_code = "plan_schema_validation_failed"
    last_error_details: list[dict[str, str]] = []
    plan: AnalysisPlan | None = None

    for attempt in range(1, MAX_PLANNER_ATTEMPTS + 1):
        try:
            ai_message = caller(messages, model=target_model)
        except ValueError as exc:
            msg = str(exc)
            is_missing_key = "missing" in msg.lower() and "key" in msg.lower()
            err_code = "provider_unavailable" if is_missing_key else "provider_empty_response"
            logger.warning(
                "analytics.planner.provider_value_error code=%s error_type=%s attempt=%d model=%s request_id=%s",
                err_code,
                type(exc).__name__,
                attempt,
                target_model,
                corr,
            )
            return PlannerOutcome(
                ok=False,
                model_used=target_model,
                error_code=err_code,
                error_message=_safe_error_message_for_code(err_code),
            )
        except Exception as exc:
            logger.warning(
                "analytics.planner.provider_error code=provider_unavailable error_type=%s attempt=%d model=%s request_id=%s",
                type(exc).__name__,
                attempt,
                target_model,
                corr,
            )
            return PlannerOutcome(
                ok=False,
                model_used=target_model,
                error_code="provider_unavailable",
                error_message=_safe_error_message_for_code("provider_unavailable"),
            )

        raw_text = ai_message.content if isinstance(ai_message, AIMessage) else str(ai_message)
        if not isinstance(raw_text, str) or not raw_text.strip():
            logger.warning(
                "analytics.planner.empty_content code=provider_empty_response attempt=%d model=%s request_id=%s",
                attempt,
                target_model,
                corr,
            )
            return PlannerOutcome(
                ok=False,
                model_used=target_model,
                error_code="provider_empty_response",
                error_message=_safe_error_message_for_code("provider_empty_response"),
            )

        try:
            parsed_dict = _extract_json_object(raw_text)
        except (json.JSONDecodeError, ValueError) as exc:
            last_error_code = "invalid_json"
            last_error_details = [
                {
                    "loc": "$",
                    "type": type(exc).__name__,
                    "msg": "Response must be one valid JSON object with no surrounding prose or NaN/Infinity.",
                }
            ]
            logger.warning(
                "analytics.planner.invalid_json error_type=%s attempt=%d model=%s request_id=%s",
                type(exc).__name__,
                attempt,
                target_model,
                corr,
            )
            if attempt < MAX_PLANNER_ATTEMPTS:
                messages = _build_repair_messages(
                    cleaned_question,
                    profile,
                    error_code=last_error_code,
                    error_details=last_error_details,
                )
                continue
            return PlannerOutcome(
                ok=False,
                model_used=target_model,
                error_code="invalid_json",
                error_message=_safe_error_message_for_code("invalid_json"),
            )

        normalized_dict = _strip_null_optional_defaults(parsed_dict)
        try:
            plan = AnalysisPlan.model_validate(normalized_dict)
            break
        except ValidationError as exc:
            last_error_code = _classify_validation_error(exc)
            last_error_details = _summarize_validation_errors(exc)
            logger.warning(
                "analytics.planner.validation_failed code=%s error_type=ValidationError issues=%s attempt=%d model=%s request_id=%s",
                last_error_code,
                [(d["loc"], d["type"]) for d in last_error_details],
                attempt,
                target_model,
                corr,
            )
            if attempt < MAX_PLANNER_ATTEMPTS:
                messages = _build_repair_messages(
                    cleaned_question,
                    profile,
                    error_code=last_error_code,
                    error_details=last_error_details,
                )
                continue
            return PlannerOutcome(
                ok=False,
                model_used=target_model,
                error_code=last_error_code,
                error_message=_safe_error_message_for_code(last_error_code),
            )

    if plan is None:
        return PlannerOutcome(
            ok=False,
            model_used=target_model,
            error_code=last_error_code,
            error_message=_safe_error_message_for_code(last_error_code),
        )

    # 4. Post-LLM safety check on every plan string field.
    if _contains_unsafe_plan_strings(plan):
        logger.warning(
            "analytics.planner.unsafe_generated_plan model=%s request_id=%s",
            target_model,
            corr,
        )
        return PlannerOutcome(
            ok=True,
            plan=AnalysisPlan(
                intent_status="rejected_unsafe",
                refusal_reason="Generated plan contained disallowed code-like expressions and was blocked.",
                confidence=1.0,
            ),
            model_used=target_model,
            handoff_required=True,
            handoff_reason="unsafe_generated_plan",
        )

    # 5. Non-ready statuses pass cleanly without execution.
    if plan.intent_status != "ready":
        handoff = plan.intent_status == "rejected_unsafe" or plan.confidence < LOW_CONFIDENCE_THRESHOLD
        reason = (
            "unsafe_analytics_request"
            if plan.intent_status == "rejected_unsafe"
            else ("low_confidence" if plan.confidence < LOW_CONFIDENCE_THRESHOLD else None)
        )
        diag_code = "unsupported_operation" if plan.intent_status == "unsupported" else None
        return PlannerOutcome(
            ok=True,
            plan=plan,
            model_used=target_model,
            error_code=diag_code,
            handoff_required=handoff,
            handoff_reason=reason,
        )

    # 6. Validate all column references against the real dataset schema.
    validated_plan, unknown_cols = _canonicalize_and_validate_columns(plan, profile)
    if unknown_cols:
        logger.info(
            "analytics.planner.unknown_column count=%d model=%s request_id=%s",
            len(unknown_cols),
            target_model,
            corr,
        )
        available = [c.name for c in profile.columns[:20]]
        return PlannerOutcome(
            ok=True,
            plan=AnalysisPlan(
                intent_status="clarification_needed",
                clarification_question=(
                    f"Column(s) {unknown_cols} do not exist in this dataset. "
                    f"Available columns include: {', '.join(available)}. Which column should I analyze?"
                ),
                confidence=0.4,
            ),
            model_used=target_model,
            error_code="unknown_column",
            handoff_required=True,
            handoff_reason="unknown_column_reference",
        )

    handoff_req = validated_plan.confidence < LOW_CONFIDENCE_THRESHOLD
    return PlannerOutcome(
        ok=True,
        plan=validated_plan,
        model_used=target_model,
        handoff_required=handoff_req,
        handoff_reason="low_confidence" if handoff_req else None,
    )
