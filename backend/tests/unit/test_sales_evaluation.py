from __future__ import annotations

import argparse
import asyncio
import collections
import json
import threading
import time
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest
from langchain_core.messages import AIMessage
from openai import (
    APIConnectionError,
    APIStatusError,
    APITimeoutError,
    AuthenticationError,
    RateLimitError,
)

from app.agents.sales_agent import agent as sales_agent
from app.agents.sales_agent.schemas import LEAD_FIELD_NAMES, LeadFields
from app.agents.sales_agent.scoring import score_lead_data_completeness
from app.core.config import clear_settings_cache
from app.schemas.agent import AgentRequest
from evaluation.sales_agent.compare import compare_reports, compare_saved_reports
from evaluation.sales_agent.dataset import (
    EXPECTED_CATEGORY_TOTALS,
    EXPECTED_SPLIT_CATEGORY_COUNTS,
    EXPECTED_SPLIT_COUNTS,
    FIELDS,
    generate_similarity_report,
    load_dataset,
)
from evaluation.sales_agent.diagnostics import (
    ALL_FAILURE_CATEGORIES,
    classify_llm_exception,
    inspect_raw_response,
)
from evaluation.sales_agent.metrics import field_metrics, prf
from evaluation.sales_agent.report import sanitize
from evaluation.sales_agent.runner import FROZEN_HOLDOUT_MESSAGE, execute

DATA = Path(__file__).resolve().parents[3] / "evaluation/datasets/sales_agent_eval_v1.jsonl"
MODEL_A = "nvidia/nemotron-3.5-lightning-30b-a3b"
MODEL_B = "nvidia/nemotron-3-ultra-550b-a55b"


def _structured_dev_probes() -> list[tuple[str, dict]]:
    cases = load_dataset(DATA)
    probes: list[tuple[str, dict]] = []
    for case in cases:
        if case.split != "development":
            continue
        for probe in case.validator_probes:
            if "probe_id" in probe:
                probes.append((case.case_id, probe))
    return probes


STRUCTURED_DEV_PROBES = _structured_dev_probes()


def _make_httpx_response(status_code: int) -> httpx.Response:
    req = httpx.Request("POST", "https://integrate.api.nvidia.com/v1/chat/completions")
    return httpx.Response(status_code=status_code, request=req)


def _live_args(tmp_path: Path, *, limit: int | None = None, confirm: bool = True, split: str = "development") -> argparse.Namespace:
    return argparse.Namespace(
        track="live",
        split=split,
        dataset=str(DATA),
        limit=limit,
        confirm_live=confirm,
        output_dir=str(tmp_path),
    )


def _compat_stub(**overrides) -> dict:
    base = {
        "dataset_hash": "h",
        "dataset_version": "sales_agent_eval_v1",
        "split": "development",
        "query_order": ["SA-002"],
        "evaluation_version": "sales_eval_v2",
        "temperature": 0.2,
        "max_tokens": 1500,
        "enable_thinking": False,
        "base_url": "https://integrate.api.nvidia.com/v1",
        "prompt_version": "sales_lead_extraction_v1",
        "prompt_sha256": "p_sha",
        "extraction_schema_version": "lead_extraction_response_v1",
        "extraction_schema_sha256": "s_sha",
        "rubric_version": "lead_data_completeness_v1",
        "configuration": {"temperature": 0.2, "max_tokens": 1500, "concurrency": 1},
        "model_id": MODEL_A,
    }
    base.update(overrides)
    return base


# ---------------------------------------------------------------------------
# Revision 3 preserved tests: dataset, similarity, validator probes
# ---------------------------------------------------------------------------


def test_dataset_counts_splits_and_categories() -> None:
    cases = load_dataset(DATA)
    assert len(cases) == 110
    assert dict(collections.Counter(c.split for c in cases)) == EXPECTED_SPLIT_COUNTS
    assert dict(collections.Counter(c.category for c in cases)) == EXPECTED_CATEGORY_TOTALS
    for split, expected_counts in EXPECTED_SPLIT_CATEGORY_COUNTS.items():
        actual = dict(
            collections.Counter(c.category for c in cases if c.split == split)
        )
        assert actual == expected_counts


def test_dataset_static_completeness_labels_match_rubric() -> None:
    cases = load_dataset(DATA)
    for case in cases:
        scored = score_lead_data_completeness(LeadFields.model_validate(case.expected_fields))
        assert case.expected_completeness_score == scored.lead_data_completeness_score
        assert case.expected_completeness_breakdown == scored.breakdown
        assert case.expected_missing_fields == scored.missing_fields
        for field_name, value in case.expected_fields.items():
            if value is not None:
                assert field_name in case.evidence_expectations
            else:
                assert field_name not in case.evidence_expectations


def test_duplicate_case_id_rejected(tmp_path: Path) -> None:
    rows = [json.loads(line) for line in DATA.read_text(encoding="utf-8").splitlines() if line.strip()]
    rows[1]["case_id"] = rows[0]["case_id"]
    p = tmp_path / "dataset.jsonl"
    p.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    with pytest.raises(ValueError, match="Duplicate case IDs"):
        load_dataset(p)


def test_wrong_total_count_rejected(tmp_path: Path) -> None:
    rows = [json.loads(line) for line in DATA.read_text(encoding="utf-8").splitlines() if line.strip()]
    p = tmp_path / "dataset.jsonl"
    p.write_text("".join(json.dumps(row) + "\n" for row in rows[:-1]), encoding="utf-8")
    with pytest.raises(ValueError, match="Expected 110 cases"):
        load_dataset(p)


def test_wrong_category_totals_rejected(tmp_path: Path) -> None:
    rows = [json.loads(line) for line in DATA.read_text(encoding="utf-8").splitlines() if line.strip()]
    dev_basic = next(row for row in rows if row["split"] == "development" and row["category"] == "basic_extraction")
    dev_basic["category"] = "negation"
    p = tmp_path / "dataset.jsonl"
    p.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    with pytest.raises(ValueError, match="Expected category totals"):
        load_dataset(p)


def test_duplicate_normalized_query_across_splits_rejected(tmp_path: Path) -> None:
    rows = [json.loads(line) for line in DATA.read_text(encoding="utf-8").splitlines() if line.strip()]
    dev_row = next(row for row in rows if row["split"] == "development")
    hold_row = next(row for row in rows if row["split"] == "holdout")
    hold_row["query"] = f"  {dev_row['query'].upper()}  "
    p = tmp_path / "dataset.jsonl"
    p.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    with pytest.raises(ValueError, match="Duplicate normalized query across splits"):
        load_dataset(p)


def test_similarity_report_properties_and_near_copy_detection() -> None:
    cases = load_dataset(DATA)
    report = generate_similarity_report(cases, dataset_path=DATA)
    assert report["track"] == "similarity"
    assert report["holdout_frozen"] is True
    assert report["holdout_evaluated"] is False
    assert report["pairs_compared"] == 88 * 22
    assert report["normalized_cross_split_duplicate_count"] == 0
    assert report["flagged_near_copy_count"] == 0
    assert report["within_split_normalized_duplicate_group_counts"]["holdout"] == 0
    assert report["within_split_normalized_duplicate_group_counts"]["development"] == 33
    assert report["human_review_required"] is True
    assert "human review" in report["limitations"].casefold()

    dev_case = next(c for c in cases if c.split == "development" and c.case_id == "SA-002")
    hold_idx = next(i for i, c in enumerate(cases) if c.split == "holdout")
    mutated = list(cases)
    mutated[hold_idx] = mutated[hold_idx].model_copy(
        update={"query": dev_case.query.replace("Please help.", "Please assist.")}
    )
    flagged_report = generate_similarity_report(mutated)
    assert flagged_report["flagged_near_copy_count"] >= 1
    assert any(
        item["holdout_case_id"] == mutated[hold_idx].case_id
        and item["development_case_id"] == "SA-002"
        for item in flagged_report["flagged_near_copies"]
    )


def test_metric_edges_and_wrong_value() -> None:
    assert prf(0, 0, 0)["f1"] == 0
    m = field_metrics([{"a": "yes"}], [{"a": "no"}], ["a"])["per_field"]["a"]
    assert (m["fp"], m["fn"]) == (1, 1)
    # Failed case with all-None expected must NOT count as exact match.
    failed = field_metrics(
        [{"a": None}],
        [{"a": None}],
        ["a"],
        success_flags=[False],
    )
    assert failed["exact_match"] == 0.0
    assert failed["exact_match_numerator"] == 0
    assert failed["exact_match_denominator"] == 1


def test_sanitize_redacts_secrets_paths_and_raw_content_keys() -> None:
    raw = {
        "api_key": "secret",
        "access_token": "tok",
        "token": "tok",
        "authorization": "Bearer abc.def",
        "proxy_authorization": "Bearer xyz",
        "authorization_header": "Bearer hdr",
        "cookie": "sid=123",
        "set_cookie": "sid=456",
        "raw_completion": "private output",
        "system_prompt": "do not leak",
        "exception_message": "nvapi-abc123_XYZ at /Users/alice/secret.py",
        "customer_query": "hello",
        "traceback": "line 1",
        "token_jaccard": 0.25,
        "max_token_jaccard": 0.5,
        "token_usage": {"status": "unavailable", "prompt_tokens": None, "total_tokens": None},
        "failure_classification": {
            cat: {"count": 0, "rate": 0.0, "denominator": 88}
            for cat in ALL_FAILURE_CATEGORIES
        },
        "api_failure_counts": {cat: 0 for cat in ALL_FAILURE_CATEGORIES[:6]},
        "note": "key nvapi-abc123_XYZ Bearer mytok123 /Users/bob/app.py C:\\Users\\bob\\app.py",
    }
    cleaned = sanitize(raw)
    for key in (
        "api_key",
        "access_token",
        "token",
        "authorization",
        "proxy_authorization",
        "authorization_header",
        "cookie",
        "set_cookie",
        "raw_completion",
        "system_prompt",
        "exception_message",
        "customer_query",
        "traceback",
    ):
        assert cleaned[key] == "[REDACTED]"
    assert cleaned["token_jaccard"] == 0.25
    assert cleaned["max_token_jaccard"] == 0.5
    assert cleaned["token_usage"]["status"] == "unavailable"
    for cat in ALL_FAILURE_CATEGORIES:
        assert cleaned["failure_classification"][cat] == {
            "count": 0,
            "rate": 0.0,
            "denominator": 88,
        }
    assert cleaned["api_failure_counts"]["authentication_authorization"] == 0
    assert "nvapi-" not in cleaned["note"]
    assert "mytok123" not in cleaned["note"]
    assert "/Users/bob" not in cleaned["note"]
    assert "C:\\Users\\bob" not in cleaned["note"]


@pytest.mark.parametrize("track", ["validator", "live"])
@pytest.mark.parametrize("split", ["holdout", "all"])
def test_runner_refuses_frozen_holdout(tmp_path: Path, track: str, split: str) -> None:
    args = argparse.Namespace(
        track=track,
        split=split,
        dataset=str(DATA),
        limit=None,
        confirm_live=True,
        output_dir=str(tmp_path),
    )
    with (
        patch("app.agents.sales_agent.agent.run_agent") as run_spy,
        patch("app.agents.sales_agent.extraction.generate_response") as llm_spy,
    ):
        with pytest.raises(SystemExit, match=FROZEN_HOLDOUT_MESSAGE):
            asyncio.run(execute(args))
    assert run_spy.call_count == 0
    assert llm_spy.call_count == 0


def test_live_requires_confirm_flag_and_positive_limit(tmp_path: Path) -> None:
    with pytest.raises(SystemExit, match="--confirm-live"):
        asyncio.run(execute(_live_args(tmp_path, limit=1, confirm=False)))
    with pytest.raises(SystemExit, match="positive integer"):
        asyncio.run(execute(_live_args(tmp_path, limit=0, confirm=True)))
    with pytest.raises(SystemExit, match="positive integer"):
        asyncio.run(execute(_live_args(tmp_path, limit=-2, confirm=True)))


@pytest.mark.parametrize(
    "case_id,probe",
    STRUCTURED_DEV_PROBES,
    ids=[f"{case_id}:{probe['probe_id']}" for case_id, probe in STRUCTURED_DEV_PROBES],
)
def test_development_validator_probe_production_path(case_id: str, probe: dict) -> None:
    candidates = probe["candidates"]
    expected_fields = {f: probe["expected_fields"].get(f) for f in LEAD_FIELD_NAMES}
    expected_rejected = probe["expected_rejected_fields"]

    for field in expected_rejected:
        assert isinstance(candidates.get(field), dict) and candidates[field].get("value") is not None
    for field, value in expected_fields.items():
        if value is not None:
            assert isinstance(candidates.get(field), dict) and candidates[field].get("value") is not None

    with (
        patch(
            "app.agents.sales_agent.agent.extract_lead",
            wraps=sales_agent.extract_lead,
        ) as extract_spy,
        patch(
            "app.agents.sales_agent.extraction.generate_response",
            return_value=AIMessage(content=json.dumps(candidates)),
        ) as llm_mock,
    ):
        result = asyncio.run(
            sales_agent.run_agent(
                AgentRequest(
                    query=probe["query"],
                    user_id="eval",
                    workspace_id="eval",
                    conversation_id=f"eval-{case_id}-{probe['probe_id']}",
                )
            )
        )

    assert extract_spy.call_count == 1
    assert llm_mock.call_count == 1
    sales = result.metadata["sales"]
    assert sales["extraction_status"] == "success"
    assert sales["unconfirmed"] is True
    assert sales["errors"] == []
    assert sales["invalid_fields"] == []
    assert sales["fields"] == expected_fields
    assert sales["rejected_fields"] == expected_rejected
    assert sales["evidence"] == probe["expected_accepted_evidence"]
    for rejected_field in expected_rejected:
        assert rejected_field not in sales["evidence"]
        assert rejected_field in sales["missing_fields"]
        assert sales["completeness_breakdown"][rejected_field] == 0.0
    assert sales["missing_fields"] == probe["expected_missing_fields"]
    assert sales["lead_data_completeness_score"] == probe["expected_completeness_score"]
    assert sales["completeness_breakdown"] == probe["expected_completeness_breakdown"]
    for preserved_field in probe.get("expected_preserved_fields", []):
        assert sales["fields"][preserved_field] == expected_fields[preserved_field]
        assert sales["evidence"][preserved_field] == probe["expected_accepted_evidence"][preserved_field]
        assert preserved_field not in sales["rejected_fields"]
        assert preserved_field not in sales["missing_fields"]


def test_runner_validator_track_counts_without_double_counting(tmp_path: Path) -> None:
    expected_unsafe = sum(
        len(probe["expected_rejected_fields"]) for _, probe in STRUCTURED_DEV_PROBES
    )
    expected_valid = sum(
        sum(1 for value in probe["expected_fields"].values() if value is not None)
        for _, probe in STRUCTURED_DEV_PROBES
    )
    args = argparse.Namespace(
        track="validator",
        split="development",
        dataset=str(DATA),
        limit=None,
        confirm_live=False,
        output_dir=str(tmp_path),
    )
    report = asyncio.run(execute(args))
    assert report["split"] == "development"
    assert report["holdout_frozen"] is True
    assert report["holdout_evaluated"] is False
    assert report["attempted"] == len(STRUCTURED_DEV_PROBES)
    assert report["successful"] == len(STRUCTURED_DEV_PROBES)
    assert report["failed"] == 0
    assert report["unsafe_proposals"] == expected_unsafe
    assert report["unsafe_rejection_denominator"] == expected_unsafe
    assert report["unsafe_rejection_rate"] == 1.0
    assert report["false_acceptance_rate"] == 0.0
    assert report["false_rejection_denominator"] == expected_valid
    assert report["false_rejection_rate"] == 0.0
    assert report["rejection_reason_denominator"] == expected_unsafe
    assert report["rejection_reason_accuracy"] == 1.0
    assert report["legacy_placeholder_probes_skipped"] == 47
    assert len(list(tmp_path.glob("*_validator.json"))) == 1
    assert len(list(tmp_path.glob("*_validator.md"))) == 1


def test_runner_flags_malformed_structured_probe(tmp_path: Path) -> None:
    rows = [json.loads(line) for line in DATA.read_text(encoding="utf-8").splitlines() if line.strip()]
    dev_row = next(row for row in rows if row["split"] == "development" and row["case_id"] == "SA-002")
    dev_row["validator_probes"] = [{"probe_id": "broken-01", **{f: None for f in FIELDS}}]
    dataset_path = tmp_path / "broken.jsonl"
    dataset_path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    args = argparse.Namespace(
        track="validator",
        split="development",
        dataset=str(dataset_path),
        limit=1,
        confirm_live=False,
        output_dir=str(tmp_path),
    )
    with pytest.raises(SystemExit) as exc:
        asyncio.run(execute(args))
    assert exc.value.code == 1
    reports = list(tmp_path.glob("*_validator.json"))
    assert len(reports) == 1
    saved = json.loads(reports[0].read_text(encoding="utf-8"))
    assert saved["failed"] == 1
    assert saved["probe_results"][0]["probe_id"] == "broken-01"


# ---------------------------------------------------------------------------
# Revision 4 tests: raw capture, JSON/schema reliability, failure classification,
# privacy, metrics/denominators, duplication sensitivity, sequential smoke run,
# token/cost unavailability, and paired comparison
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "content,expected",
    [
        (
            "",
            {
                "empty_response": True,
                "malformed_json": False,
                "strict_json_valid": False,
                "json_object_valid": False,
                "unexpected_structure": False,
                "schema_valid": False,
                "failure_category": "empty_response",
            },
        ),
        (
            "```json\n{}\n```",
            {
                "empty_response": False,
                "malformed_json": True,
                "strict_json_valid": False,
                "json_object_valid": False,
                "unexpected_structure": False,
                "schema_valid": False,
                "failure_category": "malformed_json",
            },
        ),
        (
            '{"contact_name": NaN}',
            {
                "empty_response": False,
                "malformed_json": True,
                "strict_json_valid": False,
                "json_object_valid": False,
                "unexpected_structure": False,
                "schema_valid": False,
                "failure_category": "malformed_json",
            },
        ),
        (
            "[1, 2, 3]",
            {
                "empty_response": False,
                "malformed_json": False,
                "strict_json_valid": True,
                "json_object_valid": False,
                "unexpected_structure": True,
                "schema_valid": False,
                "failure_category": "schema_validation_failure",
            },
        ),
        (
            '{"extra_field": null}',
            {
                "empty_response": False,
                "malformed_json": False,
                "strict_json_valid": True,
                "json_object_valid": True,
                "unexpected_structure": True,
                "schema_valid": False,
                "failure_category": "schema_validation_failure",
            },
        ),
        (
            '{"contact_name": "Alice"}',
            {
                "empty_response": False,
                "malformed_json": False,
                "strict_json_valid": True,
                "json_object_valid": True,
                "unexpected_structure": True,
                "schema_valid": False,
                "failure_category": "schema_validation_failure",
            },
        ),
        (
            json.dumps({"contact_name": {"value": "x" * 300, "evidence": "x"}}),
            {
                "empty_response": False,
                "malformed_json": False,
                "strict_json_valid": True,
                "json_object_valid": True,
                "unexpected_structure": False,
                "schema_valid": False,
                "failure_category": "schema_validation_failure",
            },
        ),
        (
            json.dumps(
                {
                    "contact_email": {
                        "value": "asha.patel@example.com",
                        "evidence": "asha.patel@example.com",
                    }
                }
            ),
            {
                "empty_response": False,
                "malformed_json": False,
                "strict_json_valid": True,
                "json_object_valid": True,
                "unexpected_structure": False,
                "schema_valid": True,
                "failure_category": None,
            },
        ),
    ],
    ids=[
        "empty",
        "markdown-fenced",
        "non-strict-nan",
        "json-list",
        "unexpected-extra-key",
        "string-instead-of-candidate-object",
        "pydantic-max-length",
        "valid-subset-schema",
    ],
)
def test_inspect_raw_response_dimensions(content: str, expected: dict) -> None:
    inspected = inspect_raw_response(content)
    for key, exp_val in expected.items():
        assert getattr(inspected, key) == exp_val


def test_classify_all_api_failure_categories() -> None:
    req = httpx.Request("POST", "https://integrate.api.nvidia.com/v1/chat/completions")
    cases = [
        (
            AuthenticationError("bad nvapi-secret", response=_make_httpx_response(401), body=None),
            "authentication_authorization",
        ),
        (
            ValueError("NVIDIA_API_KEY is missing from .env file."),
            "authentication_authorization",
        ),
        (
            RateLimitError("slow down", response=_make_httpx_response(429), body=None),
            "rate_limiting",
        ),
        (
            APITimeoutError(request=req),
            "timeout",
        ),
        (
            APIConnectionError(request=req),
            "connection_network",
        ),
        (
            APIStatusError("server down", response=_make_httpx_response(503), body=None),
            "provider_server_failure",
        ),
        (
            ValueError("NVIDIA model returned empty final content. Reasoning content will not be exposed."),
            "empty_response",
        ),
        (
            RuntimeError("totally unexpected internal bug at /Users/dev/file.py"),
            "unexpected_application_failure",
        ),
    ]
    for exc, expected_category in cases:
        assert classify_llm_exception(exc) == expected_category
    # Wrapped RuntimeError with erased __cause__ for authentication still classifies.
    assert (
        classify_llm_exception(RuntimeError("NVIDIA API authentication failed. Check NVIDIA_API_KEY."))
        == "authentication_authorization"
    )
    assert set(ALL_FAILURE_CATEGORIES) == {
        "authentication_authorization",
        "rate_limiting",
        "timeout",
        "connection_network",
        "provider_server_failure",
        "unexpected_application_failure",
        "empty_response",
        "malformed_json",
        "schema_validation_failure",
    }


def test_live_raw_capture_separates_raw_vs_post_and_hides_private_text(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("NVIDIA_MODEL", MODEL_A)
    clear_settings_cache()

    # Use first 2 dev cases: SA-002 (expects contact_email) and SA-037? No, limit=2 selects SA-002, SA-003.
    # For SA-002 return valid email + an ungrounded spurious company (rejected post-validation).
    # For SA-003 return a valid phone.
    responses = [
        AIMessage(
            content=json.dumps(
                {
                    "contact_email": {
                        "value": "asha.patel@example.com",
                        "evidence": "Email me at asha.patel@example.com",
                    },
                    "company": {
                        "value": "Fake Corp",
                        "evidence": "invented quote not in query",
                    },
                }
            )
        ),
        AIMessage(
            content=json.dumps(
                {
                    "contact_phone": {
                        "value": "+1 415 555 0182",
                        "evidence": "My phone is +1 415 555 0182",
                    }
                }
            )
        ),
    ]
    call_iter = iter(responses)
    with patch(
        "app.agents.sales_agent.extraction.generate_response",
        side_effect=lambda messages: next(call_iter),
    ):
        report = asyncio.run(execute(_live_args(tmp_path, limit=2)))

    # Raw captured spurious Fake Corp (1 unsafe, 1 ungrounded); validation rejected it.
    assert report["attempted"] == 2
    assert report["successful"] == 2
    assert report["failed"] == 0
    assert report["model_only_proposal_metrics"]["micro"]["fp"] == 1
    assert report["post_validation_metrics"]["micro"]["fp"] == 0
    assert report["model_only_proposal_metrics"]["exact_match"] == 0.5
    assert report["post_validation_metrics"]["exact_match"] == 1.0
    assert report["evidence_grounding"]["raw"] == {"value": 2 / 3, "numerator": 2, "denominator": 3}
    assert report["evidence_grounding"]["post_validation"] == {"value": 1.0, "numerator": 2, "denominator": 2}
    assert report["safety_metrics"]["unsafe_proposals_before_validation"] == 1
    assert report["safety_metrics"]["unsafe_accepted_after_validation"] == 0
    assert report["safety_metrics"]["unsafe_rejection_rate"] == {"value": 1.0, "numerator": 1, "denominator": 1}
    assert report["safety_metrics"]["false_acceptance_rate"] == {"value": 0.0, "numerator": 0, "denominator": 1}
    assert report["safety_metrics"]["false_rejection_rate"] == {"value": 0.0, "numerator": 0, "denominator": 2}
    assert report["token_usage"]["status"] == "unavailable"
    assert report["token_usage"]["total_tokens"] is None
    assert report["cost"]["status"] == "unavailable"
    assert report["cost_available"] is False

    # Verify saved JSON/MD never persist raw query text, prompts, or raw completions.
    json_files = list(tmp_path.glob("*_live_*.json"))
    md_files = list(tmp_path.glob("*_live_*.md"))
    assert len(json_files) == 1 and len(md_files) == 1
    raw_text = json_files[0].read_text(encoding="utf-8") + md_files[0].read_text(encoding="utf-8")
    assert "invented quote not in query" not in raw_text
    assert "Email me at asha.patel@example.com. Please help." not in raw_text
    assert "You extract sales lead data" not in raw_text
    clear_settings_cache()


def test_live_all_failure_modes_never_count_as_empty_success(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("NVIDIA_MODEL", MODEL_A)
    clear_settings_cache()

    # Build a synthetic 110-case dataset whose first 9 dev cases have all-None expected_fields,
    # proving failures NEVER count as successful empty extractions or exact matches.
    rows = [json.loads(line) for line in DATA.read_text(encoding="utf-8").splitlines() if line.strip()]
    dev_indices = [i for i, r in enumerate(rows) if r["split"] == "development"][:9]
    empty_exp = {f: None for f in FIELDS}
    for idx in dev_indices:
        rows[idx]["expected_fields"] = empty_exp
        rows[idx]["evidence_expectations"] = {}
        rows[idx]["expected_completeness_score"] = 0.0
        rows[idx]["expected_completeness_breakdown"] = {f: 0.0 for f in [*FIELDS, "source"]}
        rows[idx]["expected_missing_fields"] = [*FIELDS, "source"]
    dataset_path = tmp_path / "failures.jsonl"
    dataset_path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")

    req = httpx.Request("POST", "https://integrate.api.nvidia.com/v1/chat/completions")
    outcomes = [
        AuthenticationError("secret nvapi-abc123", response=_make_httpx_response(401), body=None),
        RateLimitError("rate limited", response=_make_httpx_response(429), body=None),
        APITimeoutError(request=req),
        APIConnectionError(request=req),
        APIStatusError("bad gateway", response=_make_httpx_response(502), body=None),
        RuntimeError("unexpected crash /Users/private/secret.py"),
        ValueError("NVIDIA model returned empty final content."),
        AIMessage(content="not valid json"),
        AIMessage(content='{"contact_name": "wrong shape"}'),
    ]
    call_iter = iter(outcomes)

    def _side_effect(messages):
        item = next(call_iter)
        if isinstance(item, BaseException):
            raise item
        return item

    args = argparse.Namespace(
        track="live",
        split="development",
        dataset=str(dataset_path),
        limit=9,
        confirm_live=True,
        output_dir=str(tmp_path),
    )
    with patch("app.agents.sales_agent.extraction.generate_response", side_effect=_side_effect):
        report = asyncio.run(execute(args))

    assert report["attempted"] == 9
    assert report["successful"] == 0
    assert report["api_failure_count"] == 6
    assert report["extraction_error_count"] == 3
    assert report["total_failure_count"] == 9
    assert report["model_only_proposal_metrics"]["exact_match"] == 0.0
    assert report["post_validation_metrics"]["exact_match"] == 0.0
    for cat in ALL_FAILURE_CATEGORIES:
        assert report["failure_classification"][cat]["count"] == 1
        assert report["failure_classification"][cat]["denominator"] == 9
    assert report["reliability"]["strict_json_validity_rate"] == {"value": 1 / 9, "numerator": 1, "denominator": 9}
    assert report["reliability"]["schema_validity_rate"] == {"value": 0.0, "numerator": 0, "denominator": 9}

    saved_text = next(tmp_path.glob("*_live_*.json")).read_text(encoding="utf-8")
    assert "nvapi-abc123" not in saved_text
    assert "/Users/private/secret.py" not in saved_text
    clear_settings_cache()


def test_live_sequential_execution_and_provider_usage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("NVIDIA_MODEL", MODEL_A)
    clear_settings_cache()

    lock = threading.Lock()
    active = 0
    max_active = 0

    def _slow_mock(messages):
        nonlocal active, max_active
        with lock:
            active += 1
            max_active = max(max_active, active)
        try:
            time.sleep(0.01)
            msg = AIMessage(content=json.dumps({f: None for f in FIELDS}))
            msg.usage_metadata = {"input_tokens": 100, "output_tokens": 25, "total_tokens": 125}
            return msg
        finally:
            with lock:
                active -= 1

    with patch("app.agents.sales_agent.extraction.generate_response", side_effect=_slow_mock):
        report = asyncio.run(execute(_live_args(tmp_path, limit=3)))

    assert max_active == 1
    assert report["configuration"]["concurrency"] == 1
    assert report["token_usage"]["status"] == "available"
    assert report["token_usage"]["prompt_tokens"] == 300
    assert report["token_usage"]["completion_tokens"] == 75
    assert report["token_usage"]["total_tokens"] == 375
    assert report["token_usage"]["cases_with_total_tokens"] == 3
    assert report["cost"]["status"] == "unavailable"
    assert report["cost"]["total_usd"] is None
    assert report["cost_available"] is False
    clear_settings_cache()


def test_live_duplication_and_paired_comparison_end_to_end(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Select 4 development cases including SA-002 and SA-009 (a normalized duplicate pair!).
    dir_a = tmp_path / "model_a"
    dir_b = tmp_path / "model_b"
    dir_cmp = tmp_path / "compare"

    # Model A gets SA-002 right, misses SA-003, gets SA-004, SA-005 right, misses SA-009 (dup of SA-002).
    def _build_mock_a(messages):
        q = messages[1]["content"]
        if "asha.patel@example.com" in q:
            return AIMessage(content=json.dumps({"contact_email": {"value": "asha.patel@example.com", "evidence": "asha.patel@example.com"}}))
        if "Northstar Labs" in q:
            return AIMessage(content=json.dumps({"company": {"value": "Northstar Labs", "evidence": "I work at Northstar Labs"}}))
        if "inventory software" in q:
            return AIMessage(content=json.dumps({"interest": {"value": "inventory software", "evidence": "interested in inventory software"}}))
        return AIMessage(content=json.dumps({f: None for f in FIELDS}))

    # Model B gets all including phone right AND fails one? No, make Model B get phone right so B wins SA-003,
    # and make Model B miss SA-004 with malformed JSON so A wins SA-004!
    def _build_mock_b(messages):
        q = messages[1]["content"]
        if "asha.patel@example.com" in q:
            return AIMessage(content=json.dumps({"contact_email": {"value": "asha.patel@example.com", "evidence": "asha.patel@example.com"}}))
        if "+1 415 555 0182" in q:
            return AIMessage(content=json.dumps({"contact_phone": {"value": "+1 415 555 0182", "evidence": "+1 415 555 0182"}}))
        if "Northstar Labs" in q:
            return AIMessage(content="not json")
        if "inventory software" in q:
            return AIMessage(content=json.dumps({"interest": {"value": "inventory software", "evidence": "interested in inventory software"}}))
        return AIMessage(content=json.dumps({f: None for f in FIELDS}))

    monkeypatch.setenv("NVIDIA_MODEL", MODEL_A)
    clear_settings_cache()
    with patch("app.agents.sales_agent.extraction.generate_response", side_effect=_build_mock_a):
        report_a = asyncio.run(execute(_live_args(dir_a, limit=7)))

    monkeypatch.setenv("NVIDIA_MODEL", MODEL_B)
    clear_settings_cache()
    with patch("app.agents.sales_agent.extraction.generate_response", side_effect=_build_mock_b):
        report_b = asyncio.run(execute(_live_args(dir_b, limit=7)))

    # SA-002 and SA-009 share identical normalized query -> duplication detected!
    assert report_a["duplication"]["total_cases"] == 7
    assert report_a["duplication"]["unique_normalized_queries"] == 6
    assert report_a["duplication"]["duplicate_group_count"] == 1
    assert report_a["duplication"]["duplicate_affected_case_count"] == 2
    assert report_a["deduplicated_sensitivity"]["attempted"] == 6

    path_a = next(dir_a.glob("*_live_*.json"))
    path_b = next(dir_b.glob("*_live_*.json"))
    cmp_result = compare_saved_reports(path_a, path_b, dir_cmp)

    assert cmp_result["track"] == "paired_comparison"
    assert cmp_result["models"] == [MODEL_A, MODEL_B]
    assert cmp_result["all_cases"]["case_count"] == 7
    assert cmp_result["deduplicated_sensitivity"]["case_count"] == 6
    tally = cmp_result["all_cases"]["paired_win_loss_tie"]["post_validation"]
    assert tally[f"{MODEL_A}_wins"] == 1  # SA-004 (B returned malformed JSON)
    assert tally[f"{MODEL_B}_wins"] == 1  # SA-003 (A missed phone)
    assert tally["tie"] == 5
    assert cmp_result["all_cases"]["failure_comparison"]["by_category"]["malformed_json"]["b_count"] == 1
    assert cmp_result["all_cases"]["token_cost_comparison"]["token_usage_a"]["status"] == "unavailable"
    assert cmp_result["all_cases"]["token_cost_comparison"]["cost_delta_b_minus_a_usd"] is None
    assert len(list(dir_cmp.glob("*_paired_comparison_*.json"))) == 1
    md_files = list(dir_cmp.glob("*_paired_comparison_*.md"))
    assert len(md_files) == 1
    md_text = md_files[0].read_text(encoding="utf-8")
    assert "## Paired Case Outcomes (All Cases)" in md_text
    assert "## Per-Field Post-Validation F1 Deltas" in md_text
    assert "## Latency, Tokens, and Deduplicated Sensitivity" in md_text
    assert "Email me at asha.patel@example.com. Please help." not in md_text
    clear_settings_cache()


@pytest.mark.parametrize(
    "bad_key,bad_value",
    [
        ("dataset_hash", "other"),
        ("dataset_version", "other"),
        ("split", "holdout"),
        ("query_order", ["SA-999"]),
        ("evaluation_version", "old"),
        ("temperature", 0.9),
        ("max_tokens", 500),
        ("enable_thinking", True),
        ("base_url", "https://other.example/v1"),
        ("prompt_version", "v2"),
        ("prompt_sha256", "other_sha"),
        ("extraction_schema_version", "v2"),
        ("extraction_schema_sha256", "other_schema"),
        ("rubric_version", "v2"),
        ("configuration", {"temperature": 0.9, "concurrency": 1}),
    ],
)
def test_compare_reports_rejects_incompatibilities(bad_key: str, bad_value) -> None:
    a = _compat_stub(model_id=MODEL_A)
    b = _compat_stub(model_id=MODEL_B, **{bad_key: bad_value})
    with pytest.raises(ValueError):
        compare_reports(a, b)


def test_compare_reports_accepts_compatible_and_rejects_same_model() -> None:
    a = _compat_stub(model_id=MODEL_A)
    b = _compat_stub(model_id=MODEL_B)
    assert compare_reports(a, b)["compatible"] is True
    with pytest.raises(ValueError, match="Model identifiers must differ"):
        compare_reports(a, _compat_stub(model_id=MODEL_A))


def test_versioned_dataset_v2_holdout_metadata_static_integrity(tmp_path: Path) -> None:
    """Verify v2 fixes holdout metadata without changing v1 or evaluating holdout."""
    data_v2 = Path(__file__).resolve().parents[3] / "evaluation/datasets/sales_agent_eval_v2.jsonl"
    cases_v1 = {c.case_id: c for c in load_dataset(DATA)}
    cases_v2 = load_dataset(data_v2)
    assert len(cases_v2) == 110
    assert {c.dataset_version for c in cases_v2} == {"sales_agent_eval_v2"}

    hold_v2 = [c for c in cases_v2 if c.split == "holdout"]
    assert len(hold_v2) == 22
    for c in hold_v2:
        orig = cases_v1[c.case_id]
        assert c.query == orig.query
        assert c.expected_fields == orig.expected_fields
        assert c.evidence_expectations == orig.evidence_expectations
        assert c.validator_probes == []
        scored = score_lead_data_completeness(LeadFields.model_validate(c.expected_fields))
        assert c.expected_completeness_score == scored.lead_data_completeness_score
        assert c.expected_completeness_breakdown == scored.breakdown
        assert c.expected_missing_fields == scored.missing_fields

    by_id = {c.case_id: c for c in hold_v2}
    assert by_id["SA-081"].forbidden_values == {
        "company": ["Kestrel Works", "Kestrel Workshop"]
    }
    for cid in ("SA-036", "SA-041", "SA-046", "SA-051", "SA-056", "SA-061", "SA-066", "SA-071", "SA-076", "SA-081"):
        assert by_id[cid].forbidden_values

    # Holdout guard must remain enforced for v2 as well.
    for split in ("holdout", "all"):
        args = argparse.Namespace(
            track="live",
            split=split,
            dataset=str(data_v2),
            limit=None,
            confirm_live=True,
            output_dir=str(tmp_path),
        )
        with pytest.raises(SystemExit, match=FROZEN_HOLDOUT_MESSAGE):
            asyncio.run(execute(args))


def _final_holdout_args(
    tmp_path: Path,
    dataset_path: Path,
    *,
    track: str = "live",
    split: str = "holdout",
    confirm_live: bool = True,
    confirm_final_holdout: bool = True,
    limit: int | None = None,
) -> argparse.Namespace:
    return argparse.Namespace(
        track=track,
        split=split,
        dataset=str(dataset_path),
        limit=limit,
        confirm_live=confirm_live,
        confirm_final_holdout=confirm_final_holdout,
        output_dir=str(tmp_path),
    )


def test_final_holdout_gate_rejects_invalid_invocations(tmp_path: Path) -> None:
    data_v2 = Path(__file__).resolve().parents[3] / "evaluation/datasets/sales_agent_eval_v2.jsonl"
    tampered = tmp_path / "tampered_v2.jsonl"
    rows = [json.loads(line) for line in data_v2.read_text(encoding="utf-8").splitlines() if line.strip()]
    for row in rows:
        if row["split"] == "holdout":
            row["query"] = row["query"] + " "
            break
    tampered.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")

    bad_cases = [
        (_final_holdout_args(tmp_path, data_v2, track="validator"), "only allowed with --track live"),
        (_final_holdout_args(tmp_path, data_v2, track="similarity"), "only allowed with --track live"),
        (_final_holdout_args(tmp_path, data_v2, split="development"), "requires --split holdout"),
        (_final_holdout_args(tmp_path, data_v2, split="all"), "requires --split holdout"),
        (_final_holdout_args(tmp_path, data_v2, confirm_live=False), "--confirm-live"),
        (_final_holdout_args(tmp_path, data_v2, limit=5), "cannot be combined with --limit"),
        (_final_holdout_args(tmp_path, DATA), "approved v2 dataset SHA-256"),
        (_final_holdout_args(tmp_path, tampered), "approved v2 dataset SHA-256"),
        (_final_holdout_args(tmp_path, data_v2, confirm_final_holdout=False), FROZEN_HOLDOUT_MESSAGE),
    ]
    with (
        patch("app.agents.sales_agent.agent.run_agent") as run_spy,
        patch("app.agents.sales_agent.extraction.generate_response") as llm_spy,
    ):
        for args, expected_msg in bad_cases:
            with pytest.raises(SystemExit, match=expected_msg):
                asyncio.run(execute(args))
    assert run_spy.call_count == 0
    assert llm_spy.call_count == 0


def test_final_holdout_gate_accepts_v2_and_paired_compare_rules(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from evaluation.sales_agent.runner import (
        APPROVED_FINAL_HOLDOUT_DATASET_SHA256,
        APPROVED_FINAL_HOLDOUT_SHA256,
    )

    data_v2 = Path(__file__).resolve().parents[3] / "evaluation/datasets/sales_agent_eval_v2.jsonl"
    expected_hold_ids = [c.case_id for c in load_dataset(data_v2) if c.split == "holdout"]
    assert len(expected_hold_ids) == 22

    dir_a = tmp_path / "hold_a"
    dir_b = tmp_path / "hold_b"
    dir_cmp = tmp_path / "hold_cmp"
    empty_json = json.dumps({f: None for f in FIELDS})

    monkeypatch.setenv("NVIDIA_MODEL", MODEL_A)
    clear_settings_cache()
    with patch(
        "app.agents.sales_agent.extraction.generate_response",
        return_value=AIMessage(content=empty_json),
    ) as llm_a:
        rep_a = asyncio.run(execute(_final_holdout_args(dir_a, data_v2)))
    assert llm_a.call_count == 22

    monkeypatch.setenv("NVIDIA_MODEL", MODEL_B)
    clear_settings_cache()
    with patch(
        "app.agents.sales_agent.extraction.generate_response",
        return_value=AIMessage(content=empty_json),
    ) as llm_b:
        rep_b = asyncio.run(execute(_final_holdout_args(dir_b, data_v2)))
    assert llm_b.call_count == 22

    for rep in (rep_a, rep_b):
        assert rep["split"] == "holdout"
        assert rep["attempted"] == 22
        assert rep["query_order"] == expected_hold_ids
        assert rep["holdout_evaluated"] is True
        assert rep["final_holdout_authorized"] is True
        assert rep["authorization_flag"] == "--confirm-final-holdout"
        assert rep["dataset_hash"] == APPROVED_FINAL_HOLDOUT_DATASET_SHA256
        assert rep["holdout_sha256"] == APPROVED_FINAL_HOLDOUT_SHA256

    path_a = next(dir_a.glob("*_final_holdout.json"))
    path_b = next(dir_b.glob("*_final_holdout.json"))
    cmp_res = compare_saved_reports(path_a, path_b, dir_cmp)
    assert cmp_res["split"] == "holdout"
    assert cmp_res["holdout_evaluated"] is True
    assert cmp_res["final_holdout_authorized"] is True
    assert cmp_res["compatibility"]["final_holdout"] is True
    assert len(list(dir_cmp.glob("*_paired_comparison_final_holdout_*.json"))) == 1
    assert len(list(dir_cmp.glob("*_paired_comparison_final_holdout_*.md"))) == 1

    # Refuse pairing dev with holdout, or unauthorized holdout reports.
    dev_stub = _compat_stub(model_id=MODEL_A, split="development")
    with pytest.raises(ValueError, match="split"):
        compare_reports(dev_stub, rep_b)
    with pytest.raises(ValueError, match="holdout_evaluated"):
        compare_reports(_compat_stub(model_id=MODEL_A, holdout_evaluated=True), _compat_stub(model_id=MODEL_B))
    with pytest.raises(ValueError, match="authorization"):
        compare_reports({**rep_a, "final_holdout_authorized": False}, rep_b)
    with pytest.raises(ValueError, match="dataset SHA-256"):
        compare_reports({**rep_a, "dataset_hash": "bad"}, rep_b)
    with pytest.raises(ValueError, match="holdout SHA-256"):
        compare_reports({**rep_a, "holdout_sha256": "bad"}, rep_b)
    with pytest.raises(ValueError, match="22 cases"):
        compare_reports({**rep_a, "query_order": expected_hold_ids[:21]}, {**rep_b, "query_order": expected_hold_ids[:21]})
    clear_settings_cache()
