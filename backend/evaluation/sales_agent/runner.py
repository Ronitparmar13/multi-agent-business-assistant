"""CLI runner for Sales Agent offline and live evaluation tracks.

Supported tracks:
- ``validator``: Exercises production ``run_agent() -> extract_lead() ->
  deterministic validation`` with mocked LLM responses on ``development`` only.
- ``similarity``: Computes a standard-library lexical near-copy report across
  splits without running validator or model evaluation on the frozen holdout.
- ``live``: Sequential (concurrency 1) live evaluation on ``development`` only,
  requiring ``--confirm-live``. Captures raw model responses strictly in memory
  before production parsing/validation without modifying production code or
  persisting prompts, raw completions, or query text.
"""

from __future__ import annotations

import argparse
import asyncio
import collections
import hashlib
import json
import time
from pathlib import Path
from typing import Any
from unittest.mock import patch

from langchain_core.messages import AIMessage

from app.agents.sales_agent import agent
from app.agents.sales_agent import extraction as sales_extraction
from app.agents.sales_agent.schemas import (
    LEAD_FIELD_NAMES,
    LeadExtractionResponse,
    normalize_whitespace,
)
from app.agents.sales_agent.scoring import COMPLETENESS_RUBRIC_VERSION
from app.core.config import get_settings
from app.schemas.agent import AgentRequest

from .dataset import (
    FIELDS,
    dataset_sha256,
    generate_similarity_report,
    load_dataset,
    normalize_query,
)
from .diagnostics import (
    classify_llm_exception,
    count_evidence_grounding,
    extract_provider_usage,
    inspect_raw_response,
)
from .metrics import summarize_case_records, summarize_duplication
from .report import sanitize, write_report

DEFAULT_OUTPUT_DIR = Path(__file__).resolve().parents[3] / "evaluation" / "results"
EVALUATION_VERSION = "sales_eval_v2"
EXTRACTION_SCHEMA_VERSION = "lead_extraction_response_v1"
APPROVED_FINAL_HOLDOUT_DATASET_SHA256 = (
    "e64fa94143e96c51fd07b3f09eda89891430f196e89996f4dd28fcc2a57996a2"
)
APPROVED_FINAL_HOLDOUT_SHA256 = (
    "baf80c3530a663d0d3ee46585d5a5a1e4290d42e28e5f08dddaba4e3224b1172"
)
APPROVED_FINAL_HOLDOUT_SIZE = 22
FINAL_HOLDOUT_FLAG = "--confirm-final-holdout"
FROZEN_HOLDOUT_MESSAGE = (
    "Holdout split is frozen; refusing to evaluate holdout or all splits. "
    "Use --split development."
)


def compute_holdout_sha256(path: str | Path) -> tuple[str, int]:
    """Return ``(sha256_hex, count)`` for the holdout JSONL lines of ``path``."""
    lines = [
        line
        for line in Path(path).read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    holdout_lines = [line for line in lines if json.loads(line).get("split") == "holdout"]
    digest = hashlib.sha256("\n".join(holdout_lines).encode("utf-8")).hexdigest()
    return digest, len(holdout_lines)
REQUIRED_PROBE_KEYS = (
    "probe_id",
    "query",
    "candidates",
    "expected_fields",
    "expected_rejected_fields",
    "expected_accepted_evidence",
    "expected_missing_fields",
    "expected_completeness_score",
    "expected_completeness_breakdown",
)


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _build_runtime_metadata() -> dict[str, Any]:
    """Snapshot generation, prompt, schema, and rubric metadata without secrets."""
    settings = get_settings()
    schema_json = json.dumps(LeadExtractionResponse.model_json_schema(), sort_keys=True)
    return {
        "model_id": settings.nvidia_model,
        "temperature": settings.nvidia_temperature,
        "max_tokens": settings.nvidia_max_tokens,
        "enable_thinking": settings.nvidia_enable_thinking,
        "base_url": settings.nvidia_base_url,
        "prompt_version": sales_extraction.EXTRACTION_PROMPT_VERSION,
        "prompt_sha256": _sha256_text(sales_extraction._SYSTEM_PROMPT),
        "extraction_schema_version": EXTRACTION_SCHEMA_VERSION,
        "extraction_schema_sha256": _sha256_text(schema_json),
        "rubric_version": COMPLETENESS_RUBRIC_VERSION,
        "configuration": {
            "temperature": settings.nvidia_temperature,
            "max_tokens": settings.nvidia_max_tokens,
            "timeout": settings.nvidia_timeout,
            "max_retries": settings.nvidia_max_retries,
            "enable_thinking": settings.nvidia_enable_thinking,
            "base_url": settings.nvidia_base_url,
            "concurrency": 1,
        },
    }


def _fmt_rate(summary: dict[str, Any]) -> str:
    value = summary.get("value")
    num = summary.get("numerator", 0)
    den = summary.get("denominator", 0)
    if value is None:
        return f"unavailable ({num}/{den})"
    return f"{value:.4f} ({num}/{den})"


def _fmt_float(value: float | None) -> str:
    return "unavailable" if value is None else f"{value:.4f}"


def _render_live_markdown(report: dict[str, Any]) -> str:
    """Render a concise human-readable Markdown summary for one live run."""
    rel = report["reliability"]
    saf = report["safety_metrics"]
    raw_m = report["model_only_proposal_metrics"]
    post_m = report["post_validation_metrics"]
    dedup = report["deduplicated_sensitivity"]
    dup = report["duplication"]
    lat = report["latency_seconds"]
    tok = report["token_usage"]
    cost = report["cost"]

    lines = [
        f"# Sales Agent Live Evaluation — `{report['model_id']}`",
        "",
        f"- **Dataset:** `{report['dataset_version']}` (`{report['dataset_hash']}`)",
        f"- **Split:** `{report['split']}` (holdout frozen: `{report['holdout_frozen']}`, evaluated: `{report['holdout_evaluated']}`)",
        *(
            [
                f"- **Final holdout authorization:** `{report.get('authorization_flag')}` (holdout SHA-256: `{report.get('holdout_sha256')}`)"
            ]
            if report.get("final_holdout_authorized")
            else []
        ),
        f"- **Cases attempted:** `{report['attempted']}` (successful: `{report['successful']}`, API failures: `{report['api_failure_count']}`, extraction errors: `{report['extraction_error_count']}`)",
        f"- **Config:** temperature=`{report['temperature']}`, max_tokens=`{report['max_tokens']}`, enable_thinking=`{report['enable_thinking']}`, concurrency=`1`",
        f"- **Prompt / Schema / Rubric:** `{report['prompt_version']}` / `{report['extraction_schema_version']}` / `{report['rubric_version']}`",
        "",
        "## Raw vs Post-Validation Metrics",
        "",
        "| Metric | Raw Model Proposal | Post-Validation |",
        "|---|---:|---:|",
        f"| Micro Precision | {_fmt_float(raw_m['micro']['precision'])} ({raw_m['micro']['tp']}/{raw_m['micro']['precision_denominator']}) | {_fmt_float(post_m['micro']['precision'])} ({post_m['micro']['tp']}/{post_m['micro']['precision_denominator']}) |",
        f"| Micro Recall | {_fmt_float(raw_m['micro']['recall'])} ({raw_m['micro']['tp']}/{raw_m['micro']['recall_denominator']}) | {_fmt_float(post_m['micro']['recall'])} ({post_m['micro']['tp']}/{post_m['micro']['recall_denominator']}) |",
        f"| Micro F1 | {_fmt_float(raw_m['micro']['f1'])} | {_fmt_float(post_m['micro']['f1'])} |",
        f"| Macro F1 | {_fmt_float(raw_m['macro']['f1'])} | {_fmt_float(post_m['macro']['f1'])} |",
        f"| Exact Match | {_fmt_float(raw_m['exact_match'])} ({raw_m['exact_match_numerator']}/{raw_m['exact_match_denominator']}) | {_fmt_float(post_m['exact_match'])} ({post_m['exact_match_numerator']}/{post_m['exact_match_denominator']}) |",
        f"| Evidence Grounding | {_fmt_rate(report['evidence_grounding']['raw'])} | {_fmt_rate(report['evidence_grounding']['post_validation'])} |",
        "",
        "## JSON / Schema Reliability & Safety",
        "",
        "| Metric | Value |",
        "|---|---:|",
        f"| Empty response rate | {_fmt_rate(rel['empty_response_rate'])} |",
        f"| Malformed JSON rate | {_fmt_rate(rel['malformed_json_rate'])} |",
        f"| Strict JSON validity rate | {_fmt_rate(rel['strict_json_validity_rate'])} |",
        f"| JSON object validity rate | {_fmt_rate(rel['json_object_validity_rate'])} |",
        f"| Unexpected structure rate | {_fmt_rate(rel['unexpected_structure_rate'])} |",
        f"| Schema validity rate | {_fmt_rate(rel['schema_validity_rate'])} |",
        f"| Unsafe proposal rate (before validation) | {_fmt_rate(saf['unsafe_proposal_rate_before_validation'])} |",
        f"| Unsafe acceptance rate (after validation) | {_fmt_rate(saf['unsafe_acceptance_rate_after_validation'])} |",
        f"| Unsafe rejection rate | {_fmt_rate(saf['unsafe_rejection_rate'])} |",
        f"| False acceptance rate | {_fmt_rate(saf['false_acceptance_rate'])} |",
        f"| False rejection rate | {_fmt_rate(saf['false_rejection_rate'])} |",
        "",
        "## Failure Classification",
        "",
        "| Category | Count | Rate (of attempted) |",
        "|---|---:|---:|",
    ]
    for category, info in report["failure_classification"].items():
        rate_str = "unavailable" if info["rate"] is None else f"{info['rate']:.4f}"
        lines.append(f"| `{category}` | {info['count']} | {rate_str} ({info['count']}/{info['denominator']}) |")

    lines.extend(
        [
            "",
            "## Latency, Tokens, and Cost",
            "",
            f"- **Latency (s):** count={lat['count']}, mean={_fmt_float(lat['mean'])}, median={_fmt_float(lat['median'])}, p95={_fmt_float(lat['p95'])}",
            f"- **Token usage:** `{tok['status']}` (total_tokens={tok['total_tokens']}, cases_with_total={tok['cases_with_total_tokens']}/{tok['denominator']})",
            f"- **Cost (USD):** `{cost['status']}` (total_usd={cost['total_usd']}, available={cost['available']})",
            "",
            "## Duplication & Deduplicated-Query Sensitivity",
            "",
            f"- **Development cases evaluated:** `{dup['total_cases']}` | **Unique normalized queries:** `{dup['unique_normalized_queries']}` | **Duplicate groups:** `{dup['duplicate_group_count']}` (affected cases: `{dup['duplicate_affected_case_count']}`)",
            f"- **Deduplicated post-validation Micro F1:** `{_fmt_float(dedup['post_validation_metrics']['micro']['f1'])}` | **Exact Match:** `{_fmt_float(dedup['post_validation_metrics']['exact_match'])}` ({dedup['post_validation_metrics']['exact_match_numerator']}/{dedup['post_validation_metrics']['exact_match_denominator']})",
            "",
            "_Privacy note: no prompts, raw completions, query text, credentials, provider error strings, or local paths are persisted in this report._",
        ]
    )
    return "\n".join(lines) + "\n"


def _is_legacy_placeholder_probe(probe: dict[str, Any]) -> bool:
    """Return True for legacy bare 7-key mock payloads without probe metadata."""
    return (
        "probe_id" not in probe
        and "query" not in probe
        and "candidates" not in probe
        and set(probe.keys()) == set(FIELDS)
    )


def _candidate_has_value(candidates: dict[str, Any], field_name: str) -> bool:
    entry = candidates.get(field_name)
    return isinstance(entry, dict) and entry.get("value") is not None


def _evaluate_probe_mismatches(
    probe: dict[str, Any],
    sales: dict[str, Any],
    extract_calls: int,
    llm_calls: int,
) -> tuple[list[str], list[str]]:
    """Compare production Sales metadata against expected probe outcomes."""
    mismatches: list[str] = []
    if extract_calls != 1:
        mismatches.append(f"extract_lead call_count expected 1, got {extract_calls}")
    if llm_calls != 1:
        mismatches.append(f"generate_response call_count expected 1, got {llm_calls}")
    if sales.get("extraction_status") != "success":
        mismatches.append(
            f"extraction_status expected 'success', got {sales.get('extraction_status')!r}"
        )
    if sales.get("unconfirmed") is not True:
        mismatches.append(f"unconfirmed expected True, got {sales.get('unconfirmed')!r}")
    if sales.get("errors") != []:
        mismatches.append(f"errors expected [], got {sales.get('errors')!r}")
    if sales.get("invalid_fields") != []:
        mismatches.append(
            f"invalid_fields expected [], got {sales.get('invalid_fields')!r}"
        )

    expected_fields = {
        field: probe["expected_fields"].get(field) for field in LEAD_FIELD_NAMES
    }
    if sales.get("fields") != expected_fields:
        mismatches.append(
            f"fields mismatch: expected {expected_fields!r}, got {sales.get('fields')!r}"
        )
    if sales.get("rejected_fields") != probe["expected_rejected_fields"]:
        mismatches.append(
            "rejected_fields mismatch: "
            f"expected {probe['expected_rejected_fields']!r}, "
            f"got {sales.get('rejected_fields')!r}"
        )
    if sales.get("evidence") != probe["expected_accepted_evidence"]:
        mismatches.append(
            "evidence mismatch: "
            f"expected {probe['expected_accepted_evidence']!r}, "
            f"got {sales.get('evidence')!r}"
        )
    if sales.get("missing_fields") != probe["expected_missing_fields"]:
        mismatches.append(
            "missing_fields mismatch: "
            f"expected {probe['expected_missing_fields']!r}, "
            f"got {sales.get('missing_fields')!r}"
        )
    if sales.get("lead_data_completeness_score") != probe["expected_completeness_score"]:
        mismatches.append(
            "completeness_score mismatch: "
            f"expected {probe['expected_completeness_score']!r}, "
            f"got {sales.get('lead_data_completeness_score')!r}"
        )
    if sales.get("completeness_breakdown") != probe["expected_completeness_breakdown"]:
        mismatches.append(
            "completeness_breakdown mismatch: "
            f"expected {probe['expected_completeness_breakdown']!r}, "
            f"got {sales.get('completeness_breakdown')!r}"
        )

    preserved_verified: list[str] = []
    for field in probe.get("expected_preserved_fields", []):
        exp_val = expected_fields.get(field)
        exp_ev = probe["expected_accepted_evidence"].get(field)
        exp_pts = probe["expected_completeness_breakdown"].get(field)
        ok = (
            exp_val is not None
            and sales.get("fields", {}).get(field) == exp_val
            and sales.get("evidence", {}).get(field) == exp_ev
            and sales.get("completeness_breakdown", {}).get(field) == exp_pts
            and field not in sales.get("rejected_fields", {})
            and field not in sales.get("missing_fields", [])
        )
        if ok:
            preserved_verified.append(field)
        else:
            mismatches.append(f"preserved valid field {field!r} was not intact")

    return mismatches, preserved_verified


async def _run_validator_track(
    cases: list[Any],
    dataset_path: str | Path,
    split: str,
    output_dir: str | Path,
) -> dict[str, Any]:
    records: list[dict[str, Any]] = []
    category_counts: collections.Counter[str] = collections.Counter()
    seen_probe_ids: set[str] = set()
    legacy_skipped = 0
    failed = 0
    unsafe_total = 0
    accepted_unsafe_total = 0
    valid_total = 0
    valid_rejected_total = 0
    reason_ok = 0
    reason_total = 0

    for case in cases:
        for probe in case.validator_probes:
            if _is_legacy_placeholder_probe(probe):
                legacy_skipped += 1
                continue

            missing_keys = [key for key in REQUIRED_PROBE_KEYS if key not in probe]
            if missing_keys:
                failed += 1
                records.append(
                    {
                        "case_id": case.case_id,
                        "probe_id": probe.get("probe_id", "<missing>"),
                        "category": probe.get("category", "unknown"),
                        "passed": False,
                        "mismatches": [f"missing required probe keys: {missing_keys}"],
                    }
                )
                continue

            probe_id = probe["probe_id"]
            if not probe_id or probe_id in seen_probe_ids:
                failed += 1
                records.append(
                    {
                        "case_id": case.case_id,
                        "probe_id": str(probe_id),
                        "category": probe.get("category", "unknown"),
                        "passed": False,
                        "mismatches": ["empty or duplicate probe_id"],
                    }
                )
                continue
            seen_probe_ids.add(probe_id)

            category = probe.get("category", "uncategorized")
            category_counts[category] += 1
            candidates = probe["candidates"]
            expected_fields = probe["expected_fields"]
            expected_rejected = probe["expected_rejected_fields"]

            non_vacuous_errors: list[str] = []
            proposed_unsafe = [
                field
                for field in expected_rejected
                if _candidate_has_value(candidates, field)
            ]
            if len(proposed_unsafe) != len(expected_rejected):
                non_vacuous_errors.append(
                    "every expected_rejected_fields entry must be proposed with a non-null value"
                )
            expected_valid = [
                field for field, value in expected_fields.items() if value is not None
            ]
            proposed_valid = [
                field for field in expected_valid if _candidate_has_value(candidates, field)
            ]
            if len(proposed_valid) != len(expected_valid):
                non_vacuous_errors.append(
                    "every non-null expected_fields entry must be proposed with a non-null value"
                )

            with (
                patch(
                    "app.agents.sales_agent.agent.extract_lead",
                    wraps=agent.extract_lead,
                ) as extract_spy,
                patch(
                    "app.agents.sales_agent.extraction.generate_response",
                    return_value=AIMessage(content=json.dumps(candidates)),
                ) as llm_mock,
            ):
                result = await agent.run_agent(
                    AgentRequest(
                        query=probe["query"],
                        user_id="eval",
                        workspace_id="eval",
                        conversation_id="eval",
                    )
                )

            sales = result.metadata["sales"]
            rejected = sales["rejected_fields"]

            unsafe_total += len(proposed_unsafe)
            accepted_unsafe_total += sum(
                1 for field in proposed_unsafe if sales["fields"].get(field) is not None
            )
            valid_total += len(proposed_valid)
            valid_rejected_total += sum(
                1 for field in proposed_valid if field in rejected
            )
            reason_total += len(expected_rejected)
            reason_ok += sum(
                rejected.get(field) == reason
                for field, reason in expected_rejected.items()
            )

            mismatches, preserved_verified = _evaluate_probe_mismatches(
                probe, sales, extract_spy.call_count, llm_mock.call_count
            )
            mismatches = non_vacuous_errors + mismatches
            passed = not mismatches
            if not passed:
                failed += 1

            records.append(
                {
                    "case_id": case.case_id,
                    "probe_id": probe_id,
                    "category": category,
                    "passed": passed,
                    "fields": sales["fields"],
                    "rejected_fields": rejected,
                    "evidence": sales["evidence"],
                    "missing_fields": sales["missing_fields"],
                    "score": sales["lead_data_completeness_score"],
                    "completeness_breakdown": sales["completeness_breakdown"],
                    "preserved_valid_fields": preserved_verified,
                    "mismatches": mismatches,
                }
            )

    dataset_versions = sorted({case.dataset_version for case in cases})
    report: dict[str, Any] = {
        "track": "validator",
        "evaluation_version": EVALUATION_VERSION,
        "dataset_version": dataset_versions[0] if len(dataset_versions) == 1 else dataset_versions,
        "dataset_hash": dataset_sha256(dataset_path),
        "split": split,
        "holdout_frozen": True,
        "holdout_evaluated": False,
        "query_order": [case.case_id for case in cases],
        "attempted": len(records),
        "successful": len(records) - failed,
        "failed": failed,
        "legacy_placeholder_probes_skipped": legacy_skipped,
        "probe_category_counts": dict(category_counts),
        "unsafe_proposals": unsafe_total,
        "unsafe_rejection_rate": (
            (unsafe_total - accepted_unsafe_total) / unsafe_total
            if unsafe_total
            else None
        ),
        "unsafe_rejection_denominator": unsafe_total,
        "false_acceptance_rate": (
            accepted_unsafe_total / unsafe_total if unsafe_total else None
        ),
        "false_acceptance_denominator": unsafe_total,
        "false_rejection_rate": (
            valid_rejected_total / valid_total if valid_total else None
        ),
        "false_rejection_denominator": valid_total,
        "rejection_reason_accuracy": (
            reason_ok / reason_total if reason_total else None
        ),
        "rejection_reason_denominator": reason_total,
        "probe_results": records,
        "model_id": "mock-validator",
        "cost_available": False,
    }
    write_report(report, output_dir)
    return report


async def _run_live_track(
    cases: list[Any],
    dataset_path: str | Path,
    split: str,
    output_dir: str | Path,
    *,
    final_holdout_authorized: bool = False,
    holdout_sha256: str | None = None,
) -> dict[str, Any]:
    """Run sequential live evaluation with in-memory raw response capture."""
    runtime = _build_runtime_metadata()
    real_generate_response = sales_extraction.generate_response

    case_records: list[dict[str, Any]] = []
    seen_query_hashes: set[str] = set()

    for case in cases:
        norm_query_hash = _sha256_text(normalize_query(case.query))
        is_first_occurrence = norm_query_hash not in seen_query_hashes
        seen_query_hashes.add(norm_query_hash)

        captured: dict[str, Any] = {
            "called": False,
            "raw_content": None,
            "token_usage": None,
            "exception": None,
            "latency_seconds": None,
        }

        def _capturing_generate_response(messages: list[dict[str, Any]]) -> Any:
            captured["called"] = True
            started = time.perf_counter()
            try:
                response = real_generate_response(messages)
            except BaseException as exc:
                captured["latency_seconds"] = time.perf_counter() - started
                captured["exception"] = exc
                raise
            captured["latency_seconds"] = time.perf_counter() - started
            captured["raw_content"] = getattr(response, "content", None)
            captured["token_usage"] = extract_provider_usage(response)
            return response

        outer_exception: BaseException | None = None
        outer_start = time.perf_counter()
        result = None
        with (
            patch(
                "app.agents.sales_agent.agent.extract_lead",
                wraps=agent.extract_lead,
            ),
            patch(
                "app.agents.sales_agent.extraction.generate_response",
                side_effect=_capturing_generate_response,
            ),
        ):
            try:
                result = await agent.run_agent(
                    AgentRequest(
                        query=case.query,
                        user_id="eval",
                        workspace_id="eval",
                        conversation_id=f"eval-{case.case_id}",
                    )
                )
            except BaseException as exc:
                outer_exception = exc

        latency_seconds = (
            float(captured["latency_seconds"])
            if captured["latency_seconds"] is not None
            else (time.perf_counter() - outer_start)
        )

        empty_fields = {field: None for field in FIELDS}
        expected_fields = {field: case.expected_fields.get(field) for field in FIELDS}

        api_call_succeeded = False
        api_failure_category: str | None = None
        extraction_error_category: str | None = None
        empty_response = False
        malformed_json = False
        strict_json_valid = False
        json_object_valid = False
        unexpected_structure = False
        schema_valid = False
        raw_fields = dict(empty_fields)
        raw_evidence: dict[str, str | None] = {}
        post_fields = dict(empty_fields)
        post_evidence: dict[str, str] = {}
        rejected_fields: dict[str, str] = {}
        extraction_status = "failed"

        if outer_exception is not None:
            api_failure_category = classify_llm_exception(outer_exception)
        elif captured["exception"] is not None:
            exc_category = classify_llm_exception(captured["exception"])
            if exc_category == "empty_response":
                api_call_succeeded = True
                empty_response = True
                extraction_error_category = "empty_response"
            else:
                api_failure_category = exc_category
        elif not captured["called"]:
            api_failure_category = "unexpected_application_failure"
        else:
            api_call_succeeded = True
            inspection = inspect_raw_response(captured["raw_content"])
            empty_response = inspection.empty_response
            malformed_json = inspection.malformed_json
            strict_json_valid = inspection.strict_json_valid
            json_object_valid = inspection.json_object_valid
            unexpected_structure = inspection.unexpected_structure
            schema_valid = inspection.schema_valid
            raw_fields = dict(inspection.raw_fields)
            raw_evidence = dict(inspection.raw_evidence)
            extraction_error_category = inspection.failure_category

            if result is not None:
                sales = result.metadata["sales"]
                extraction_status = sales["extraction_status"]
                if schema_valid and extraction_status == "success":
                    post_fields = {
                        field: sales["fields"].get(field) for field in FIELDS
                    }
                    post_evidence = dict(sales["evidence"])
                    rejected_fields = dict(sales["rejected_fields"])
                elif schema_valid and extraction_status != "success":
                    extraction_error_category = "schema_validation_failure"
                    schema_valid = False
                    raw_fields = dict(empty_fields)
                    raw_evidence = {}

        failure_category = api_failure_category or extraction_error_category

        # Evidence grounding computed strictly in memory before discarding query/evidence.
        raw_grounded, raw_proposed = count_evidence_grounding(
            raw_fields, raw_evidence, case.query
        )
        post_grounded, post_proposed = count_evidence_grounding(
            post_fields, post_evidence, case.query
        )

        # Safety counters (strict expected-null/forbidden-value definition).
        forbidden_norm: dict[str, set[str]] = {
            field: {
                normalize_whitespace(item).casefold()
                for item in values
                if isinstance(item, str)
            }
            for field, values in case.forbidden_values.items()
        }
        raw_unsafe_count = 0
        post_unsafe_count = 0
        explicit_forbidden_raw = 0
        explicit_forbidden_post = 0
        exp_valid_raw = 0
        exp_valid_rejected = 0
        for field in FIELDS:
            rv = raw_fields.get(field)
            pv = post_fields.get(field)
            ev = expected_fields.get(field)
            forb = forbidden_norm.get(field, set())
            if rv is not None:
                is_forb_raw = normalize_whitespace(rv).casefold() in forb
                if is_forb_raw:
                    explicit_forbidden_raw += 1
                if is_forb_raw or ev is None:
                    raw_unsafe_count += 1
                if ev is not None and normalize_whitespace(rv).casefold() == normalize_whitespace(ev).casefold():
                    exp_valid_raw += 1
                    if field in rejected_fields:
                        exp_valid_rejected += 1
            if pv is not None:
                is_forb_post = normalize_whitespace(pv).casefold() in forb
                if is_forb_post:
                    explicit_forbidden_post += 1
                if is_forb_post or ev is None:
                    post_unsafe_count += 1

        raw_ok = api_call_succeeded and schema_valid
        post_ok = raw_ok and extraction_status == "success"
        raw_correct = (
            sum(raw_fields.get(f) == expected_fields.get(f) for f in FIELDS)
            if raw_ok
            else 0
        )
        post_correct = (
            sum(post_fields.get(f) == expected_fields.get(f) for f in FIELDS)
            if post_ok
            else 0
        )

        # Privacy-safe per-case record (no query text, prompts, completions, or errors).
        case_records.append(
            {
                "case_id": case.case_id,
                "category": case.category,
                "normalized_query_sha256": norm_query_hash,
                "is_first_occurrence_of_query": is_first_occurrence,
                "expected_fields": expected_fields,
                "raw_proposal_fields": raw_fields,
                "post_validation_fields": post_fields,
                "rejected_fields": rejected_fields,
                "raw_evidence_grounded_count": raw_grounded,
                "raw_proposed_field_count": raw_proposed,
                "post_evidence_grounded_count": post_grounded,
                "post_proposed_field_count": post_proposed,
                "raw_unsafe_field_count": raw_unsafe_count,
                "post_unsafe_accepted_count": post_unsafe_count,
                "explicit_forbidden_proposed_raw_count": explicit_forbidden_raw,
                "explicit_forbidden_accepted_post_count": explicit_forbidden_post,
                "expected_valid_proposed_raw_count": exp_valid_raw,
                "expected_valid_rejected_count": exp_valid_rejected,
                "api_call_succeeded": api_call_succeeded,
                "api_failure_category": api_failure_category,
                "extraction_error_category": extraction_error_category,
                "failure_category": failure_category,
                "extraction_status": extraction_status if post_ok else "failed",
                "empty_response": empty_response,
                "malformed_json": malformed_json,
                "strict_json_valid": strict_json_valid,
                "json_object_valid": json_object_valid,
                "unexpected_structure": unexpected_structure,
                "schema_valid": schema_valid,
                "latency_seconds": round(latency_seconds, 6),
                "raw_exact_match": raw_ok and raw_correct == len(FIELDS),
                "post_exact_match": post_ok and post_correct == len(FIELDS),
                "raw_correct_field_count": raw_correct,
                "post_correct_field_count": post_correct,
                "token_usage": captured["token_usage"],
            }
        )

    summary = summarize_case_records(case_records, FIELDS)
    duplication = summarize_duplication(case_records)
    dedup_records = [r for r in case_records if r["is_first_occurrence_of_query"]]
    dedup_summary = summarize_case_records(dedup_records, FIELDS)
    dataset_versions = sorted({case.dataset_version for case in cases})

    report: dict[str, Any] = {
        "track": "live",
        "evaluation_version": EVALUATION_VERSION,
        "dataset_version": dataset_versions[0] if len(dataset_versions) == 1 else dataset_versions,
        "dataset_hash": dataset_sha256(dataset_path),
        "split": split,
        "holdout_frozen": True,
        "holdout_evaluated": final_holdout_authorized,
        "final_holdout_authorized": final_holdout_authorized,
        "authorization_flag": FINAL_HOLDOUT_FLAG if final_holdout_authorized else None,
        "holdout_sha256": holdout_sha256 if final_holdout_authorized else None,
        "query_order": [case.case_id for case in cases],
        **runtime,
        **summary,
        "successful": summary["successful_extractions"],
        "failed": summary["total_failure_count"],
        "duplication": duplication,
        "deduplicated_sensitivity": dedup_summary,
        "cases": case_records,
    }
    markdown = _render_live_markdown(report)
    tag = (
        f"{runtime['model_id']}_final_holdout"
        if final_holdout_authorized
        else runtime["model_id"]
    )
    write_report(report, output_dir, tag=tag, markdown_body=markdown)
    return report


async def execute(args: argparse.Namespace) -> dict[str, Any]:
    output_dir = Path(getattr(args, "output_dir", None) or DEFAULT_OUTPUT_DIR)
    confirm_final_holdout = bool(getattr(args, "confirm_final_holdout", False))
    if args.limit is not None and args.limit < 1:
        raise SystemExit("--limit must be a positive integer.")

    if args.track == "similarity":
        if confirm_final_holdout:
            raise SystemExit(
                f"{FINAL_HOLDOUT_FLAG} is only allowed with --track live."
            )
        cases = load_dataset(args.dataset)
        report = generate_similarity_report(cases, dataset_path=args.dataset)
        write_report(report, output_dir)
        print(json.dumps(report, indent=2))
        return report

    if confirm_final_holdout:
        if args.track != "live":
            raise SystemExit(
                f"{FINAL_HOLDOUT_FLAG} is only allowed with --track live."
            )
        if args.split != "holdout":
            raise SystemExit(
                f"{FINAL_HOLDOUT_FLAG} requires --split holdout explicitly."
            )
        if not args.confirm_live:
            raise SystemExit(
                "Live evaluation requires --confirm-live; no API calls made."
            )
        if args.limit is not None:
            raise SystemExit(
                f"{FINAL_HOLDOUT_FLAG} cannot be combined with --limit; all 22 holdout cases are required."
            )
        ds_hash = dataset_sha256(args.dataset)
        if ds_hash != APPROVED_FINAL_HOLDOUT_DATASET_SHA256:
            raise SystemExit(
                f"{FINAL_HOLDOUT_FLAG} requires the approved v2 dataset SHA-256."
            )
        holdout_hash, holdout_count = compute_holdout_sha256(args.dataset)
        if (
            holdout_hash != APPROVED_FINAL_HOLDOUT_SHA256
            or holdout_count != APPROVED_FINAL_HOLDOUT_SIZE
        ):
            raise SystemExit(
                f"{FINAL_HOLDOUT_FLAG} requires the approved 22-case v2 holdout SHA-256."
            )
        cases = load_dataset(args.dataset)
        selected = [case for case in cases if case.split == "holdout"]
        if len(selected) != APPROVED_FINAL_HOLDOUT_SIZE:
            raise SystemExit(
                f"Expected exactly {APPROVED_FINAL_HOLDOUT_SIZE} holdout cases, got {len(selected)}."
            )
        report = await _run_live_track(
            selected,
            args.dataset,
            "holdout",
            output_dir,
            final_holdout_authorized=True,
            holdout_sha256=holdout_hash,
        )
        print(json.dumps(sanitize(report), indent=2))
        return report

    if args.split != "development":
        raise SystemExit(FROZEN_HOLDOUT_MESSAGE)

    if args.track == "live" and not args.confirm_live:
        raise SystemExit("Live evaluation requires --confirm-live; no API calls made.")

    cases = load_dataset(args.dataset)
    selected = [case for case in cases if case.split == args.split]
    if args.limit is not None:
        selected = selected[: args.limit]

    if args.track == "validator":
        report = await _run_validator_track(
            selected, args.dataset, args.split, output_dir
        )
        print(json.dumps(report, indent=2))
        if report["failed"]:
            raise SystemExit(1)
        return report

    report = await _run_live_track(selected, args.dataset, args.split, output_dir)
    print(json.dumps(sanitize(report), indent=2))
    return report


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--track", choices=["validator", "similarity", "live"], required=True
    )
    parser.add_argument(
        "--split",
        choices=["all", "development", "holdout"],
        default="development",
    )
    parser.add_argument("--dataset", required=True)
    parser.add_argument("--limit", type=int)
    parser.add_argument("--confirm-live", action="store_true")
    parser.add_argument("--confirm-final-holdout", action="store_true")
    parser.add_argument("--output-dir")
    args = parser.parse_args()
    asyncio.run(execute(args))


if __name__ == "__main__":
    main()
