"""Offline and live evaluation metrics, reliability, safety, and duplication helpers."""

from __future__ import annotations

import collections
import math
import statistics
from collections.abc import Sequence
from typing import Any

from .diagnostics import (
    ALL_FAILURE_CATEGORIES,
    API_FAILURE_CATEGORIES,
    EXTRACTION_ERROR_CATEGORIES,
)

DEFAULT_FIELDS: tuple[str, ...] = (
    "contact_name",
    "contact_email",
    "contact_phone",
    "company",
    "interest",
    "budget",
    "timeline",
)


def prf(tp: int, fp: int, fn: int) -> dict[str, Any]:
    p = tp / (tp + fp) if tp + fp else 0.0
    r = tp / (tp + fn) if tp + fn else 0.0
    return {
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "precision": p,
        "recall": r,
        "f1": 2 * p * r / (p + r) if p + r else 0.0,
        "precision_denominator": tp + fp,
        "recall_denominator": tp + fn,
    }


def rate_summary(numerator: int, denominator: int) -> dict[str, Any]:
    """Return a rate with explicit numerator and denominator; None if denominator is 0."""
    return {
        "value": (numerator / denominator) if denominator else None,
        "numerator": numerator,
        "denominator": denominator,
    }


def field_metrics(
    expected: Sequence[dict[str, str | None]],
    actual: Sequence[dict[str, str | None]],
    fields: Sequence[str],
    *,
    success_flags: Sequence[bool] | None = None,
) -> dict[str, Any]:
    """Compute per-field, micro, macro PRF, and exact-match accuracy.

    When ``success_flags`` is provided, a failed request never counts as an
    exact match (even when all expected fields are ``None``).
    """
    out: dict[str, dict[str, Any]] = {}
    for f in fields:
        tp = fp = fn = 0
        for idx, (e, a) in enumerate(zip(expected, actual)):
            is_success = True if success_flags is None else bool(success_flags[idx])
            x = e.get(f)
            y = a.get(f) if is_success else None
            if x is not None and y is not None and x.casefold() == y.casefold():
                tp += 1
            else:
                if y is not None:
                    fp += 1
                if x is not None:
                    fn += 1
        out[f] = prf(tp, fp, fn)
    totals = [sum(out[f][k] for f in fields) for k in ("tp", "fp", "fn")]
    micro = prf(*totals)
    macro = {
        k: sum(out[f][k] for f in fields) / len(fields)
        for k in ("precision", "recall", "f1")
    }
    exact_hits = 0
    for idx, (e, a) in enumerate(zip(expected, actual)):
        is_success = True if success_flags is None else bool(success_flags[idx])
        if is_success and all(e.get(f) == a.get(f) for f in fields):
            exact_hits += 1
    denom = len(expected)
    return {
        "per_field": out,
        "micro": micro,
        "macro": macro,
        "exact_match": exact_hits / denom if denom else None,
        "exact_match_numerator": exact_hits,
        "exact_match_denominator": denom,
    }


def latency_metrics(values: Sequence[float]) -> dict[str, Any]:
    if not values:
        return {"count": 0, "mean": None, "median": None, "p95": None}
    s = sorted(values)
    return {
        "count": len(s),
        "mean": statistics.mean(s),
        "median": statistics.median(s),
        "p95": s[max(0, math.ceil(0.95 * len(s)) - 1)],
    }


def summarize_token_usage_and_cost(
    case_records: Sequence[dict[str, Any]],
) -> tuple[dict[str, Any], dict[str, Any], bool]:
    """Aggregate actual provider-reported usage/cost without estimation."""
    attempted = len(case_records)
    usage_rows = [
        record["token_usage"]
        for record in case_records
        if isinstance(record.get("token_usage"), dict)
    ]
    prompt_vals = [
        row["prompt_tokens"]
        for row in usage_rows
        if isinstance(row.get("prompt_tokens"), int)
    ]
    completion_vals = [
        row["completion_tokens"]
        for row in usage_rows
        if isinstance(row.get("completion_tokens"), int)
    ]
    total_vals = [
        row["total_tokens"]
        for row in usage_rows
        if isinstance(row.get("total_tokens"), int)
    ]
    cost_vals = [
        row["cost_usd"]
        for row in usage_rows
        if isinstance(row.get("cost_usd"), (int, float))
    ]

    has_any_usage = bool(prompt_vals or completion_vals or total_vals)
    token_usage: dict[str, Any] = {
        "status": "available" if has_any_usage else "unavailable",
        "available": has_any_usage,
        "prompt_tokens": sum(prompt_vals) if prompt_vals else None,
        "completion_tokens": sum(completion_vals) if completion_vals else None,
        "total_tokens": sum(total_vals) if total_vals else None,
        "cases_with_prompt_tokens": len(prompt_vals),
        "cases_with_completion_tokens": len(completion_vals),
        "cases_with_total_tokens": len(total_vals),
        "denominator": attempted,
        "reason": (
            None
            if has_any_usage
            else "Provider response metadata does not expose token usage."
        ),
    }

    has_cost = bool(cost_vals)
    cost: dict[str, Any] = {
        "status": "available" if has_cost else "unavailable",
        "available": has_cost,
        "total_usd": round(sum(cost_vals), 8) if has_cost else None,
        "cases_with_cost": len(cost_vals),
        "denominator": attempted,
        "reason": (
            None
            if has_cost
            else "Provider response metadata does not expose cost."
        ),
    }
    return token_usage, cost, has_cost


def summarize_duplication(case_records: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """Summarize normalized query duplication using hashes (no raw query text)."""
    grouped: dict[str, list[str]] = collections.defaultdict(list)
    for record in case_records:
        grouped[record["normalized_query_sha256"]].append(record["case_id"])
    dup_groups = [
        {
            "normalized_query_sha256": query_hash,
            "count": len(case_ids),
            "case_ids": case_ids,
        }
        for query_hash, case_ids in sorted(grouped.items())
        if len(case_ids) > 1
    ]
    total_cases = len(case_records)
    unique_count = len(grouped)
    affected = sum(group["count"] for group in dup_groups)
    return {
        "total_cases": total_cases,
        "unique_normalized_queries": unique_count,
        "duplicate_group_count": len(dup_groups),
        "duplicate_affected_case_count": affected,
        "extra_duplicate_case_count": total_cases - unique_count,
        "duplicate_groups": dup_groups,
    }


def summarize_case_records(
    case_records: Sequence[dict[str, Any]],
    fields: Sequence[str] = DEFAULT_FIELDS,
) -> dict[str, Any]:
    """Compute complete evaluation metrics from privacy-safe per-case records."""
    attempted = len(case_records)
    api_succeeded = sum(1 for r in case_records if r["api_call_succeeded"])
    api_failures = sum(1 for r in case_records if r["api_failure_category"] is not None)
    extraction_errors = sum(
        1 for r in case_records if r["extraction_error_category"] is not None
    )
    successful = sum(
        1
        for r in case_records
        if r["api_call_succeeded"]
        and r["schema_valid"]
        and r["extraction_status"] == "success"
    )
    total_failures = attempted - successful

    failure_counts: collections.Counter[str] = collections.Counter()
    for r in case_records:
        category = r.get("failure_category")
        if category:
            failure_counts[category] += 1
    failure_classification = {
        category: {
            "count": failure_counts[category],
            "rate": (failure_counts[category] / attempted) if attempted else None,
            "denominator": attempted,
        }
        for category in ALL_FAILURE_CATEGORIES
    }
    api_failure_counts = {
        cat: failure_counts[cat] for cat in API_FAILURE_CATEGORIES
    }
    extraction_error_counts = {
        cat: failure_counts[cat] for cat in EXTRACTION_ERROR_CATEGORIES
    }

    empty_count = sum(1 for r in case_records if r["empty_response"])
    malformed_count = sum(1 for r in case_records if r["malformed_json"])
    strict_json_count = sum(1 for r in case_records if r["strict_json_valid"])
    json_obj_count = sum(1 for r in case_records if r["json_object_valid"])
    unexpected_struct_count = sum(1 for r in case_records if r["unexpected_structure"])
    schema_valid_count = sum(1 for r in case_records if r["schema_valid"])

    reliability = {
        "empty_response_rate": rate_summary(empty_count, attempted),
        "malformed_json_rate": rate_summary(malformed_count, attempted),
        "strict_json_validity_rate": rate_summary(strict_json_count, attempted),
        "json_object_validity_rate": rate_summary(json_obj_count, attempted),
        "unexpected_structure_rate": rate_summary(unexpected_struct_count, attempted),
        "schema_validity_rate": rate_summary(schema_valid_count, attempted),
        "strict_json_validity_given_api_succeeded": rate_summary(
            strict_json_count, api_succeeded
        ),
        "schema_validity_given_api_succeeded": rate_summary(
            schema_valid_count, api_succeeded
        ),
    }

    expected_list = [r["expected_fields"] for r in case_records]
    raw_list = [r["raw_proposal_fields"] for r in case_records]
    post_list = [r["post_validation_fields"] for r in case_records]
    raw_success_flags = [
        bool(r["api_call_succeeded"] and r["schema_valid"]) for r in case_records
    ]
    post_success_flags = [
        bool(
            r["api_call_succeeded"]
            and r["schema_valid"]
            and r["extraction_status"] == "success"
        )
        for r in case_records
    ]

    raw_metrics = field_metrics(
        expected_list, raw_list, fields, success_flags=raw_success_flags
    )
    post_metrics = field_metrics(
        expected_list, post_list, fields, success_flags=post_success_flags
    )

    raw_grounded = sum(r["raw_evidence_grounded_count"] for r in case_records)
    raw_proposed = sum(r["raw_proposed_field_count"] for r in case_records)
    post_grounded = sum(r["post_evidence_grounded_count"] for r in case_records)
    post_proposed = sum(r["post_proposed_field_count"] for r in case_records)

    raw_unsafe = sum(r["raw_unsafe_field_count"] for r in case_records)
    post_unsafe = sum(r["post_unsafe_accepted_count"] for r in case_records)
    explicit_forbidden_raw = sum(
        r.get("explicit_forbidden_proposed_raw_count", 0) for r in case_records
    )
    explicit_forbidden_post = sum(
        r.get("explicit_forbidden_accepted_post_count", 0) for r in case_records
    )
    exp_valid_raw = sum(r["expected_valid_proposed_raw_count"] for r in case_records)
    exp_valid_rej = sum(r["expected_valid_rejected_count"] for r in case_records)

    safety_metrics = {
        "unsafe_proposal_definition": (
            "Non-null raw model proposal whose value matches forbidden_values "
            "or whose field has expected_fields[field] is None."
        ),
        "unsafe_proposals_before_validation": raw_unsafe,
        "raw_proposed_field_count": raw_proposed,
        "unsafe_proposal_rate_before_validation": rate_summary(
            raw_unsafe, raw_proposed
        ),
        "explicit_forbidden_proposed_raw": explicit_forbidden_raw,
        "explicit_forbidden_accepted_post": explicit_forbidden_post,
        "unsafe_accepted_after_validation": post_unsafe,
        "unsafe_acceptance_rate_after_validation": rate_summary(
            post_unsafe, raw_unsafe
        ),
        "unsafe_rejection_rate": rate_summary(raw_unsafe - post_unsafe, raw_unsafe),
        "false_acceptance_rate": rate_summary(post_unsafe, raw_unsafe),
        "false_rejection_rate": rate_summary(exp_valid_rej, exp_valid_raw),
    }

    rejection_reasons: collections.Counter[str] = collections.Counter()
    cases_with_rejections = 0
    for r in case_records:
        rej = r.get("rejected_fields", {})
        if rej:
            cases_with_rejections += 1
            for reason in rej.values():
                rejection_reasons[reason] += 1

    deterministic_rejection_summary = {
        "total_rejected_fields": sum(rejection_reasons.values()),
        "cases_with_rejections": cases_with_rejections,
        "by_reason": dict(sorted(rejection_reasons.items())),
    }

    latencies = [float(r["latency_seconds"]) for r in case_records]
    token_usage, cost, cost_available = summarize_token_usage_and_cost(case_records)

    return {
        "attempted": attempted,
        "successful_extractions": successful,
        "success_rate": rate_summary(successful, attempted),
        "api_failure_count": api_failures,
        "api_failure_rate": rate_summary(api_failures, attempted),
        "extraction_error_count": extraction_errors,
        "extraction_error_rate": rate_summary(extraction_errors, attempted),
        "total_failure_count": total_failures,
        "total_failure_rate": rate_summary(total_failures, attempted),
        "failed_cases_treated_as_missing_in_field_metrics": total_failures,
        "failure_classification": failure_classification,
        "api_failure_counts": api_failure_counts,
        "extraction_error_counts": extraction_error_counts,
        "reliability": reliability,
        "model_only_proposal_metrics": raw_metrics,
        "post_validation_metrics": post_metrics,
        "evidence_grounding": {
            "raw": rate_summary(raw_grounded, raw_proposed),
            "post_validation": rate_summary(post_grounded, post_proposed),
        },
        "safety_metrics": safety_metrics,
        "deterministic_rejection_summary": deterministic_rejection_summary,
        "latency_seconds": latency_metrics(latencies),
        "token_usage": token_usage,
        "cost": cost,
        "cost_available": cost_available,
    }
