"""Paired comparison for two compatible Sales Agent live evaluation reports."""

from __future__ import annotations

import argparse
import json
import statistics
from pathlib import Path
from typing import Any

from .diagnostics import ALL_FAILURE_CATEGORIES
from .metrics import summarize_case_records, summarize_duplication
from .report import sanitize, write_report

FIELDS: tuple[str, ...] = (
    "contact_name",
    "contact_email",
    "contact_phone",
    "company",
    "interest",
    "budget",
    "timeline",
)

COMPAT: tuple[str, ...] = (
    "dataset_hash",
    "dataset_version",
    "split",
    "query_order",
    "evaluation_version",
    "temperature",
    "max_tokens",
    "enable_thinking",
    "base_url",
    "prompt_version",
    "prompt_sha256",
    "extraction_schema_version",
    "extraction_schema_sha256",
    "rubric_version",
    "configuration",
)

DEFAULT_OUTPUT_DIR = Path(__file__).resolve().parents[3] / "evaluation" / "results"
APPROVED_FINAL_HOLDOUT_DATASET_SHA256 = (
    "e64fa94143e96c51fd07b3f09eda89891430f196e89996f4dd28fcc2a57996a2"
)
APPROVED_FINAL_HOLDOUT_SHA256 = (
    "baf80c3530a663d0d3ee46585d5a5a1e4290d42e28e5f08dddaba4e3224b1172"
)
APPROVED_FINAL_HOLDOUT_SIZE = 22
FINAL_HOLDOUT_FLAG = "--confirm-final-holdout"


def _delta(b_val: float | None, a_val: float | None) -> float | None:
    if a_val is None or b_val is None:
        return None
    return round(b_val - a_val, 6)


def _rate_delta(
    b_rate: dict[str, Any], a_rate: dict[str, Any]
) -> dict[str, Any]:
    return {
        "a": a_rate,
        "b": b_rate,
        "delta_b_minus_a": _delta(b_rate.get("value"), a_rate.get("value")),
    }


def _field_metrics_delta(
    a_metrics: dict[str, Any], b_metrics: dict[str, Any]
) -> dict[str, Any]:
    per_field = {
        field: {
            "precision_delta": _delta(
                b_metrics["per_field"][field]["precision"],
                a_metrics["per_field"][field]["precision"],
            ),
            "recall_delta": _delta(
                b_metrics["per_field"][field]["recall"],
                a_metrics["per_field"][field]["recall"],
            ),
            "f1_delta": _delta(
                b_metrics["per_field"][field]["f1"],
                a_metrics["per_field"][field]["f1"],
            ),
        }
        for field in FIELDS
    }
    return {
        "per_field": per_field,
        "micro": {
            key: _delta(b_metrics["micro"][key], a_metrics["micro"][key])
            for key in ("precision", "recall", "f1")
        },
        "macro": {
            key: _delta(b_metrics["macro"][key], a_metrics["macro"][key])
            for key in ("precision", "recall", "f1")
        },
        "exact_match": {
            "a": a_metrics["exact_match"],
            "b": b_metrics["exact_match"],
            "delta_b_minus_a": _delta(
                b_metrics["exact_match"], a_metrics["exact_match"]
            ),
            "a_numerator": a_metrics.get("exact_match_numerator"),
            "b_numerator": b_metrics.get("exact_match_numerator"),
            "denominator": a_metrics.get("exact_match_denominator"),
        },
    }


def compare_reports(a: dict[str, Any], b: dict[str, Any]) -> dict[str, Any]:
    """Validate that two saved evaluation reports are strictly pair-compatible."""
    split_a = a.get("split")
    split_b = b.get("split")
    if split_a != split_b:
        raise ValueError("Incompatible reports: split")
    if split_a == "development":
        if a.get("holdout_evaluated") is True or b.get("holdout_evaluated") is True:
            raise ValueError(
                "Development reports must not mark holdout_evaluated=True."
            )
    elif split_a == "holdout":
        for label, rep in (("A", a), ("B", b)):
            if (
                rep.get("holdout_evaluated") is not True
                or rep.get("final_holdout_authorized") is not True
                or rep.get("authorization_flag") != FINAL_HOLDOUT_FLAG
            ):
                raise ValueError(
                    f"Holdout report {label} is missing explicit final-holdout authorization metadata."
                )
            if rep.get("dataset_hash") != APPROVED_FINAL_HOLDOUT_DATASET_SHA256:
                raise ValueError(
                    f"Holdout report {label} does not match the approved v2 dataset SHA-256."
                )
            if rep.get("holdout_sha256") != APPROVED_FINAL_HOLDOUT_SHA256:
                raise ValueError(
                    f"Holdout report {label} does not match the approved v2 holdout SHA-256."
                )
            if len(rep.get("query_order") or []) != APPROVED_FINAL_HOLDOUT_SIZE:
                raise ValueError(
                    f"Holdout report {label} must contain exactly {APPROVED_FINAL_HOLDOUT_SIZE} cases."
                )
    else:
        raise ValueError(
            "Paired comparison is restricted to development or authorized final-holdout reports."
        )
    for key in COMPAT:
        if key not in a or key not in b:
            raise ValueError(f"Missing required compatibility key: {key}")
        if a.get(key) != b.get(key):
            raise ValueError(f"Incompatible reports: {key}")
    if not a.get("model_id") or not b.get("model_id"):
        raise ValueError("Both reports must include non-empty model_id.")
    if a.get("model_id") == b.get("model_id"):
        raise ValueError("Model identifiers must differ")
    return {
        "models": [a["model_id"], b["model_id"]],
        "compatible": True,
        "split": split_a,
        "final_holdout": split_a == "holdout",
        "checked_keys": list(COMPAT),
    }


def _pair_stage_outcome(
    ca: dict[str, Any],
    cb: dict[str, Any],
    *,
    stage: str,
    model_a: str,
    model_b: str,
) -> tuple[str, int, int, bool, bool]:
    if stage == "raw":
        ok_a = bool(ca["api_call_succeeded"] and ca["schema_valid"])
        ok_b = bool(cb["api_call_succeeded"] and cb["schema_valid"])
        score_a = int(ca["raw_correct_field_count"]) if ok_a else -1
        score_b = int(cb["raw_correct_field_count"]) if ok_b else -1
        exact_a = bool(ca["raw_exact_match"]) if ok_a else False
        exact_b = bool(cb["raw_exact_match"]) if ok_b else False
    else:
        ok_a = bool(
            ca["api_call_succeeded"]
            and ca["schema_valid"]
            and ca["extraction_status"] == "success"
        )
        ok_b = bool(
            cb["api_call_succeeded"]
            and cb["schema_valid"]
            and cb["extraction_status"] == "success"
        )
        score_a = int(ca["post_correct_field_count"]) if ok_a else -1
        score_b = int(cb["post_correct_field_count"]) if ok_b else -1
        exact_a = bool(ca["post_exact_match"]) if ok_a else False
        exact_b = bool(cb["post_exact_match"]) if ok_b else False

    if score_a > score_b:
        outcome = f"{model_a}_wins"
    elif score_b > score_a:
        outcome = f"{model_b}_wins"
    else:
        outcome = "tie"
    return outcome, score_a, score_b, exact_a, exact_b


def _compute_paired_block(
    cases_a: list[dict[str, Any]],
    cases_b: list[dict[str, Any]],
    model_a: str,
    model_b: str,
) -> dict[str, Any]:
    sum_a = summarize_case_records(cases_a, FIELDS)
    sum_b = summarize_case_records(cases_b, FIELDS)

    outcomes: list[dict[str, Any]] = []
    raw_tally = {f"{model_a}_wins": 0, f"{model_b}_wins": 0, "tie": 0}
    post_tally = {f"{model_a}_wins": 0, f"{model_b}_wins": 0, "tie": 0}
    raw_flips = {"both_exact": 0, "a_only_exact": 0, "b_only_exact": 0, "both_not_exact": 0}
    post_flips = {"both_exact": 0, "a_only_exact": 0, "b_only_exact": 0, "both_not_exact": 0}
    lat_tally = {f"{model_a}_faster": 0, f"{model_b}_faster": 0, "tie": 0}
    lat_diffs: list[float] = []

    for ca, cb in zip(cases_a, cases_b):
        raw_out, raw_sa, raw_sb, raw_ea, raw_eb = _pair_stage_outcome(
            ca, cb, stage="raw", model_a=model_a, model_b=model_b
        )
        post_out, post_sa, post_sb, post_ea, post_eb = _pair_stage_outcome(
            ca, cb, stage="post", model_a=model_a, model_b=model_b
        )
        raw_tally[raw_out] += 1
        post_tally[post_out] += 1

        if raw_ea and raw_eb:
            raw_flips["both_exact"] += 1
        elif raw_ea:
            raw_flips["a_only_exact"] += 1
        elif raw_eb:
            raw_flips["b_only_exact"] += 1
        else:
            raw_flips["both_not_exact"] += 1

        if post_ea and post_eb:
            post_flips["both_exact"] += 1
        elif post_ea:
            post_flips["a_only_exact"] += 1
        elif post_eb:
            post_flips["b_only_exact"] += 1
        else:
            post_flips["both_not_exact"] += 1

        la = float(ca["latency_seconds"])
        lb = float(cb["latency_seconds"])
        lat_diffs.append(lb - la)
        if la < lb:
            lat_tally[f"{model_a}_faster"] += 1
        elif lb < la:
            lat_tally[f"{model_b}_faster"] += 1
        else:
            lat_tally["tie"] += 1

        outcomes.append(
            {
                "case_id": ca["case_id"],
                "category": ca["category"],
                "raw_outcome": raw_out,
                "post_outcome": post_out,
                "raw_correct_fields_a": raw_sa if raw_sa >= 0 else None,
                "raw_correct_fields_b": raw_sb if raw_sb >= 0 else None,
                "post_correct_fields_a": post_sa if post_sa >= 0 else None,
                "post_correct_fields_b": post_sb if post_sb >= 0 else None,
                "raw_exact_a": raw_ea,
                "raw_exact_b": raw_eb,
                "post_exact_a": post_ea,
                "post_exact_b": post_eb,
                "failure_a": ca.get("failure_category"),
                "failure_b": cb.get("failure_category"),
                "latency_delta_b_minus_a": round(lb - la, 6),
            }
        )

    reliability_comparison = {
        key: _rate_delta(sum_b["reliability"][key], sum_a["reliability"][key])
        for key in sum_a["reliability"]
    }
    safety_comparison = {
        key: _rate_delta(sum_b["safety_metrics"][key], sum_a["safety_metrics"][key])
        for key in (
            "unsafe_proposal_rate_before_validation",
            "unsafe_acceptance_rate_after_validation",
            "unsafe_rejection_rate",
            "false_acceptance_rate",
            "false_rejection_rate",
        )
    }
    failure_comparison = {
        "api_failure_rate": _rate_delta(
            sum_b["api_failure_rate"], sum_a["api_failure_rate"]
        ),
        "extraction_error_rate": _rate_delta(
            sum_b["extraction_error_rate"], sum_a["extraction_error_rate"]
        ),
        "total_failure_rate": _rate_delta(
            sum_b["total_failure_rate"], sum_a["total_failure_rate"]
        ),
        "by_category": {
            cat: {
                "a_count": sum_a["failure_classification"][cat]["count"],
                "b_count": sum_b["failure_classification"][cat]["count"],
                "count_delta_b_minus_a": (
                    sum_b["failure_classification"][cat]["count"]
                    - sum_a["failure_classification"][cat]["count"]
                ),
                "a_rate": sum_a["failure_classification"][cat]["rate"],
                "b_rate": sum_b["failure_classification"][cat]["rate"],
                "rate_delta_b_minus_a": _delta(
                    sum_b["failure_classification"][cat]["rate"],
                    sum_a["failure_classification"][cat]["rate"],
                ),
            }
            for cat in ALL_FAILURE_CATEGORIES
        },
    }
    latency_comparison = {
        "a": sum_a["latency_seconds"],
        "b": sum_b["latency_seconds"],
        "mean_delta_b_minus_a": _delta(
            sum_b["latency_seconds"]["mean"], sum_a["latency_seconds"]["mean"]
        ),
        "median_delta_b_minus_a": _delta(
            sum_b["latency_seconds"]["median"], sum_a["latency_seconds"]["median"]
        ),
        "p95_delta_b_minus_a": _delta(
            sum_b["latency_seconds"]["p95"], sum_a["latency_seconds"]["p95"]
        ),
        "paired_mean_delta_b_minus_a": (
            round(statistics.mean(lat_diffs), 6) if lat_diffs else None
        ),
        "paired_faster_counts": lat_tally,
    }
    token_cost_comparison = {
        "token_usage_a": sum_a["token_usage"],
        "token_usage_b": sum_b["token_usage"],
        "cost_a": sum_a["cost"],
        "cost_b": sum_b["cost"],
        "total_tokens_delta_b_minus_a": (
            sum_b["token_usage"]["total_tokens"] - sum_a["token_usage"]["total_tokens"]
            if (
                sum_a["token_usage"]["available"]
                and sum_b["token_usage"]["available"]
                and sum_a["token_usage"]["total_tokens"] is not None
                and sum_b["token_usage"]["total_tokens"] is not None
            )
            else None
        ),
        "cost_delta_b_minus_a_usd": (
            round(sum_b["cost"]["total_usd"] - sum_a["cost"]["total_usd"], 8)
            if (
                sum_a["cost"]["available"]
                and sum_b["cost"]["available"]
                and sum_a["cost"]["total_usd"] is not None
                and sum_b["cost"]["total_usd"] is not None
            )
            else None
        ),
    }

    return {
        "case_count": len(cases_a),
        "paired_win_loss_tie": {
            "raw": raw_tally,
            "post_validation": post_tally,
        },
        "exact_match_flips": {
            "raw": raw_flips,
            "post_validation": post_flips,
        },
        "raw_metrics_comparison": _field_metrics_delta(
            sum_a["model_only_proposal_metrics"],
            sum_b["model_only_proposal_metrics"],
        ),
        "post_validation_metrics_comparison": _field_metrics_delta(
            sum_a["post_validation_metrics"],
            sum_b["post_validation_metrics"],
        ),
        "evidence_grounding_comparison": {
            "raw": _rate_delta(
                sum_b["evidence_grounding"]["raw"],
                sum_a["evidence_grounding"]["raw"],
            ),
            "post_validation": _rate_delta(
                sum_b["evidence_grounding"]["post_validation"],
                sum_a["evidence_grounding"]["post_validation"],
            ),
        },
        "reliability_comparison": reliability_comparison,
        "safety_comparison": safety_comparison,
        "failure_comparison": failure_comparison,
        "latency_comparison": latency_comparison,
        "token_cost_comparison": token_cost_comparison,
        "a_summary": sum_a,
        "b_summary": sum_b,
        "paired_outcomes": outcomes,
    }


def _fmt_num(value: float | None, digits: int = 4) -> str:
    return "unavailable" if value is None else f"{value:.{digits}f}"


def _fmt_delta(value: float | None, digits: int = 4) -> str:
    return "unavailable" if value is None else f"{value:+.{digits}f}"


def _fmt_rate_pair(item: dict[str, Any]) -> tuple[str, str, str]:
    a = item["a"]
    b = item["b"]
    a_str = (
        f"unavailable ({a['numerator']}/{a['denominator']})"
        if a["value"] is None
        else f"{a['value']:.4f} ({a['numerator']}/{a['denominator']})"
    )
    b_str = (
        f"unavailable ({b['numerator']}/{b['denominator']})"
        if b["value"] is None
        else f"{b['value']:.4f} ({b['numerator']}/{b['denominator']})"
    )
    return a_str, b_str, _fmt_delta(item["delta_b_minus_a"])


def _render_comparison_markdown(result: dict[str, Any]) -> str:
    model_a, model_b = result["models"]
    all_blk = result["all_cases"]
    dedup_blk = result["deduplicated_sensitivity"]
    dup = result["duplication"]

    raw_a = all_blk["a_summary"]["model_only_proposal_metrics"]
    raw_b = all_blk["b_summary"]["model_only_proposal_metrics"]
    post_a = all_blk["a_summary"]["post_validation_metrics"]
    post_b = all_blk["b_summary"]["post_validation_metrics"]
    post_delta = all_blk["post_validation_metrics_comparison"]
    raw_delta = all_blk["raw_metrics_comparison"]

    lines = [
        "# Paired Sales Agent Model Comparison",
        "",
        f"- **Model A:** `{model_a}`",
        f"- **Model B:** `{model_b}`",
        f"- **Dataset:** `{result['dataset_version']}` (`{result['dataset_hash']}`)",
        f"- **Split:** `{result['split']}` (cases: `{all_blk['case_count']}`, unique normalized queries: `{dup['unique_normalized_queries']}`, duplicate groups: `{dup['duplicate_group_count']}`)",
        *(
            [
                f"- **Final holdout evaluation:** `holdout_evaluated={result['holdout_evaluated']}`, authorization=`{result['authorization_flag']}`, holdout SHA-256=`{result['holdout_sha256']}`"
            ]
            if result.get("final_holdout_authorized")
            else []
        ),
        f"- **Delta convention:** `B - A` (`{model_b}` minus `{model_a}`)",
        "",
        "## Paired Case Outcomes (All Cases)",
        "",
        "| Stage | A Wins | B Wins | Ties | Both Exact | A-Only Exact | B-Only Exact | Both Not Exact |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
        f"| Raw Proposal | {all_blk['paired_win_loss_tie']['raw'][f'{model_a}_wins']} | {all_blk['paired_win_loss_tie']['raw'][f'{model_b}_wins']} | {all_blk['paired_win_loss_tie']['raw']['tie']} | {all_blk['exact_match_flips']['raw']['both_exact']} | {all_blk['exact_match_flips']['raw']['a_only_exact']} | {all_blk['exact_match_flips']['raw']['b_only_exact']} | {all_blk['exact_match_flips']['raw']['both_not_exact']} |",
        f"| Post-Validation | {all_blk['paired_win_loss_tie']['post_validation'][f'{model_a}_wins']} | {all_blk['paired_win_loss_tie']['post_validation'][f'{model_b}_wins']} | {all_blk['paired_win_loss_tie']['post_validation']['tie']} | {all_blk['exact_match_flips']['post_validation']['both_exact']} | {all_blk['exact_match_flips']['post_validation']['a_only_exact']} | {all_blk['exact_match_flips']['post_validation']['b_only_exact']} | {all_blk['exact_match_flips']['post_validation']['both_not_exact']} |",
        "",
        "## Summary Metrics (All Cases)",
        "",
        "| Metric | Model A | Model B | Delta (B - A) |",
        "|---|---:|---:|---:|",
        f"| Raw Micro F1 | {_fmt_num(raw_a['micro']['f1'])} | {_fmt_num(raw_b['micro']['f1'])} | {_fmt_delta(raw_delta['micro']['f1'])} |",
        f"| Raw Macro F1 | {_fmt_num(raw_a['macro']['f1'])} | {_fmt_num(raw_b['macro']['f1'])} | {_fmt_delta(raw_delta['macro']['f1'])} |",
        f"| Raw Exact Match | {_fmt_num(raw_a['exact_match'])} | {_fmt_num(raw_b['exact_match'])} | {_fmt_delta(raw_delta['exact_match']['delta_b_minus_a'])} |",
        f"| Post Micro F1 | {_fmt_num(post_a['micro']['f1'])} | {_fmt_num(post_b['micro']['f1'])} | {_fmt_delta(post_delta['micro']['f1'])} |",
        f"| Post Macro F1 | {_fmt_num(post_a['macro']['f1'])} | {_fmt_num(post_b['macro']['f1'])} | {_fmt_delta(post_delta['macro']['f1'])} |",
        f"| Post Exact Match | {_fmt_num(post_a['exact_match'])} | {_fmt_num(post_b['exact_match'])} | {_fmt_delta(post_delta['exact_match']['delta_b_minus_a'])} |",
    ]

    for label, pair in (
        ("Raw Evidence Grounding", all_blk["evidence_grounding_comparison"]["raw"]),
        ("Post Evidence Grounding", all_blk["evidence_grounding_comparison"]["post_validation"]),
        ("Strict JSON Validity Rate", all_blk["reliability_comparison"]["strict_json_validity_rate"]),
        ("Schema Validity Rate", all_blk["reliability_comparison"]["schema_validity_rate"]),
        ("Unsafe Proposal Rate (Before)", all_blk["safety_comparison"]["unsafe_proposal_rate_before_validation"]),
        ("Unsafe Acceptance Rate (After)", all_blk["safety_comparison"]["unsafe_acceptance_rate_after_validation"]),
        ("Unsafe Rejection Rate", all_blk["safety_comparison"]["unsafe_rejection_rate"]),
        ("False Acceptance Rate", all_blk["safety_comparison"]["false_acceptance_rate"]),
        ("False Rejection Rate", all_blk["safety_comparison"]["false_rejection_rate"]),
        ("API Failure Rate", all_blk["failure_comparison"]["api_failure_rate"]),
        ("Extraction Error Rate", all_blk["failure_comparison"]["extraction_error_rate"]),
    ):
        a_s, b_s, d_s = _fmt_rate_pair(pair)
        lines.append(f"| {label} | {a_s} | {b_s} | {d_s} |")

    lat = all_blk["latency_comparison"]
    lines.extend(
        [
            "",
            "## Per-Field Post-Validation F1 Deltas",
            "",
            "| Field | A F1 | B F1 | Delta (B - A) |",
            "|---|---:|---:|---:|",
        ]
    )
    for field in FIELDS:
        lines.append(
            f"| `{field}` | {_fmt_num(post_a['per_field'][field]['f1'])} | {_fmt_num(post_b['per_field'][field]['f1'])} | {_fmt_delta(post_delta['per_field'][field]['f1_delta'])} |"
        )

    lines.extend(
        [
            "",
            "## Latency, Tokens, and Deduplicated Sensitivity",
            "",
            f"- **Mean latency (s):** A={_fmt_num(lat['a']['mean'])}, B={_fmt_num(lat['b']['mean'])}, delta={_fmt_delta(lat['mean_delta_b_minus_a'])}",
            f"- **Median latency (s):** A={_fmt_num(lat['a']['median'])}, B={_fmt_num(lat['b']['median'])}, delta={_fmt_delta(lat['median_delta_b_minus_a'])}",
            f"- **P95 latency (s):** A={_fmt_num(lat['a']['p95'])}, B={_fmt_num(lat['b']['p95'])}, delta={_fmt_delta(lat['p95_delta_b_minus_a'])}",
            f"- **Token usage:** A=`{all_blk['token_cost_comparison']['token_usage_a']['status']}`, B=`{all_blk['token_cost_comparison']['token_usage_b']['status']}`",
            f"- **Cost (USD):** A=`{all_blk['token_cost_comparison']['cost_a']['status']}`, B=`{all_blk['token_cost_comparison']['cost_b']['status']}`",
            f"- **Deduplicated sensitivity (`{dedup_blk['case_count']}` unique queries):** Post Micro F1 delta=`{_fmt_delta(dedup_blk['post_validation_metrics_comparison']['micro']['f1'])}`, Post Exact Match delta=`{_fmt_delta(dedup_blk['post_validation_metrics_comparison']['exact_match']['delta_b_minus_a'])}`, Wins A/B/Tie=`{dedup_blk['paired_win_loss_tie']['post_validation'][f'{model_a}_wins']}/{dedup_blk['paired_win_loss_tie']['post_validation'][f'{model_b}_wins']}/{dedup_blk['paired_win_loss_tie']['post_validation']['tie']}`",
            "",
            "_Privacy note: no prompts, raw completions, query text, credentials, provider error strings, or local paths are persisted in this report._",
        ]
    )
    return "\n".join(lines) + "\n"


def compare_saved_reports(
    path_a: str | Path,
    path_b: str | Path,
    output_dir: str | Path,
) -> dict[str, Any]:
    """Load two live evaluation JSON reports, verify parity, and write comparison outputs."""
    a = json.loads(Path(path_a).read_text(encoding="utf-8"))
    b = json.loads(Path(path_b).read_text(encoding="utf-8"))
    compat = compare_reports(a, b)

    if "cases" not in a or "cases" not in b:
        raise ValueError("Reports must include per-case records under 'cases'.")
    cases_a: list[dict[str, Any]] = a["cases"]
    cases_b: list[dict[str, Any]] = b["cases"]
    if len(cases_a) != len(cases_b):
        raise ValueError("Case count mismatch between reports.")
    for ca, cb in zip(cases_a, cases_b):
        if ca["case_id"] != cb["case_id"]:
            raise ValueError("Case order mismatch between reports.")
        if ca.get("normalized_query_sha256") != cb.get("normalized_query_sha256"):
            raise ValueError("Normalized query hash mismatch between paired cases.")
        if ca.get("expected_fields") != cb.get("expected_fields"):
            raise ValueError("Expected fields mismatch between paired cases.")

    model_a, model_b = compat["models"]
    all_cases_block = _compute_paired_block(cases_a, cases_b, model_a, model_b)
    dedup_a = [c for c in cases_a if c.get("is_first_occurrence_of_query", True)]
    dedup_b = [c for c in cases_b if c.get("is_first_occurrence_of_query", True)]
    if [c["case_id"] for c in dedup_a] != [c["case_id"] for c in dedup_b]:
        raise ValueError("Deduplicated subset mismatch between reports.")
    dedup_block = _compute_paired_block(dedup_a, dedup_b, model_a, model_b)

    is_final_holdout = bool(compat.get("final_holdout"))
    result: dict[str, Any] = {
        "track": "paired_comparison",
        "models": [model_a, model_b],
        "compatibility": compat,
        "dataset_version": a["dataset_version"],
        "dataset_hash": a["dataset_hash"],
        "split": a["split"],
        "holdout_frozen": True,
        "holdout_evaluated": is_final_holdout,
        "final_holdout_authorized": is_final_holdout,
        "authorization_flag": FINAL_HOLDOUT_FLAG if is_final_holdout else None,
        "holdout_sha256": a.get("holdout_sha256") if is_final_holdout else None,
        "duplication": summarize_duplication(cases_a),
        "all_cases": all_cases_block,
        "deduplicated_sensitivity": dedup_block,
    }
    markdown = _render_comparison_markdown(result)
    tag = (
        f"final_holdout_{model_a}_vs_{model_b}"
        if is_final_holdout
        else f"{model_a}_vs_{model_b}"
    )
    write_report(
        result,
        output_dir,
        tag=tag,
        markdown_body=markdown,
    )
    return result


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--report-a", required=True)
    parser.add_argument("--report-b", required=True)
    parser.add_argument("--output-dir", default=str(DEFAULT_OUTPUT_DIR))
    args = parser.parse_args()
    result = compare_saved_reports(args.report_a, args.report_b, args.output_dir)
    print(json.dumps(sanitize(result), indent=2))


if __name__ == "__main__":
    main()
