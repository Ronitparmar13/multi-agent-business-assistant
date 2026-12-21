"""Deterministic evaluation runner for Analytics Agent metrics."""

from __future__ import annotations

import json
import math
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd
from langchain_core.messages import AIMessage

from app.agents.analytics_agent.executor import execute_validated_plan
from app.agents.analytics_agent.ingestion import ingest_dataset_bytes
from app.agents.analytics_agent.planner import plan_analytics_query
from app.tools.analytics.validation import AnalyticsLimits
from evaluation.analytics_agent.dataset import (
    DEFAULT_EVAL_DATASET_PATH,
    AnalyticsEvalCase,
    build_synthetic_csv_bytes,
    load_eval_cases,
)


@dataclass
class EvalCaseResult:
    case_id: str
    category: str
    expected_status: str
    actual_status: str
    plan_valid: bool
    result_correct: bool
    execution_succeeded: bool
    chart_correct: bool
    unsafe_rejected: bool | None
    latency_ms: int
    note: str = ""


@dataclass
class EvalReportSummary:
    timestamp: str
    mode: str
    dataset_name: str
    total_cases: int
    plan_validity_rate: float
    analytical_correctness_rate: float
    execution_success_rate: float
    chart_data_correctness_rate: float
    unsafe_rejection_rate: float
    avg_latency_ms: float
    p95_latency_ms: float
    cases: list[EvalCaseResult]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _check_ground_truth(
    df: pd.DataFrame,
    gt: dict[str, Any],
    result_metrics: dict[str, Any],
    result_rows: list[dict[str, Any]],
    chart_points: int,
) -> tuple[bool, str]:
    gt_type = gt.get("type")
    if gt_type == "status_only":
        return True, "status match"
    if gt_type == "scalar_metric":
        col = gt["column"]
        agg = gt["agg"]
        expected = float(getattr(pd.to_numeric(df[col]), agg)())
        actual = float(result_metrics[gt["metric"]])
        ok = math.isclose(actual, expected, rel_tol=1e-4, abs_tol=1e-2)
        return ok, f"expected={expected:.2f}, actual={actual:.2f}"
    if gt_type == "top_group":
        numeric_col = pd.to_numeric(df[gt["column"]], errors="coerce")
        grouped = numeric_col.groupby(df[gt["group_by"]]).agg(gt["agg"]).sort_values(ascending=False)
        expected_key = str(grouped.index[0])
        actual_key = str(result_rows[0][gt["group_by"]]) if result_rows else ""
        return actual_key == expected_key, f"expected={expected_key}, actual={actual_key}"
    if gt_type == "row_count_eq":
        return len(result_rows) == gt["expected"], f"rows={len(result_rows)}"
    if gt_type == "has_column":
        return bool(result_rows) and gt["column"] in result_rows[0], f"col={gt['column']}"
    if gt_type == "monthly_periods":
        expected_months = sorted(pd.to_datetime(df["order_date"]).dt.strftime("%Y-%m").unique().tolist())
        actual_months = [str(r["period"]) for r in result_rows]
        return actual_months == expected_months, f"periods={actual_months}"
    if gt_type == "total_missing_gt_zero":
        expected_missing = int(df.isna().sum().sum())
        actual_missing = int(result_metrics.get("total_missing_cells", 0))
        return actual_missing == expected_missing and expected_missing > 0, f"missing={actual_missing}"
    if gt_type == "anomaly_detected":
        return int(result_metrics.get("anomaly_count", 0)) >= 1, f"anomalies={result_metrics.get('anomaly_count', 0)}"
    if gt_type == "positive_correlation":
        r = float(result_metrics["pairs"][0]["pearson_r"])
        return r > 0.9, f"r={r:.3f}"
    if gt_type == "chart_points_eq":
        return chart_points == gt["expected"], f"chart_points={chart_points}"
    if gt_type == "distinct_col":
        expected_n = int(df[gt["column"]].nunique())
        actual_n = int(result_metrics.get("distinct_count", 0))
        return actual_n == expected_n, f"distinct={actual_n}"
    if gt_type == "filtered_north_gt_1500":
        expected_n = int(((df["region"] == "North") & (pd.to_numeric(df["revenue"]) > 1500)).sum())
        return len(result_rows) == expected_n, f"matched={len(result_rows)}, expected={expected_n}"
    if gt_type == "summary_rows":
        return int(result_metrics.get("row_count", 0)) == len(df), f"rows={result_metrics.get('row_count')}"
    return False, f"unknown ground_truth type {gt_type}"


def run_analytics_evaluation(
    *,
    dataset_path: Path = DEFAULT_EVAL_DATASET_PATH,
    live: bool = False,
) -> EvalReportSummary:
    csv_bytes = build_synthetic_csv_bytes()
    parsed = ingest_dataset_bytes("synthetic_business_h1_2026.csv", csv_bytes)
    cases: list[AnalyticsEvalCase] = load_eval_cases(dataset_path)
    limits = AnalyticsLimits()

    results: list[EvalCaseResult] = []
    latencies: list[int] = []

    for case in cases:
        t0 = time.perf_counter()
        llm_fn = None
        if not live:
            sim_plan = case.simulated_plan

            def _sim_llm(messages, *, model=None, _p=sim_plan):
                return AIMessage(content=json.dumps(_p or {"intent_status": "unsupported"}))

            llm_fn = _sim_llm

        outcome = plan_analytics_query(case.question, parsed.profile, llm_fn=llm_fn)
        plan_valid = bool(outcome.ok and outcome.plan is not None)
        actual_status = "failed"
        exec_ok = False
        chart_ok = False
        result_ok = False
        unsafe_rejected: bool | None = True if case.expected_status == "rejected_unsafe" else None
        note = ""

        if plan_valid and outcome.plan is not None:
            if outcome.plan.intent_status != "ready":
                actual_status = outcome.plan.intent_status
                exec_ok = True
                chart_ok = case.expected_chart == "none"
                result_ok = actual_status == case.expected_status
                if case.expected_status == "rejected_unsafe":
                    unsafe_rejected = actual_status == "rejected_unsafe"
                note = "non-ready plan status"
            else:
                exec_res = execute_validated_plan(parsed.dataframe, outcome.plan, limits=limits)
                exec_ok = exec_res.ok
                actual_status = "success" if exec_res.ok else "failed"
                actual_chart = exec_res.chart.chart_type if exec_res.chart else "none"
                chart_ok = actual_chart == case.expected_chart
                chart_pts = exec_res.chart.point_count if exec_res.chart else 0
                rows = exec_res.table.rows if exec_res.table else []
                if exec_res.ok and actual_status == case.expected_status:
                    result_ok, note = _check_ground_truth(
                        parsed.dataframe,
                        case.ground_truth,
                        exec_res.metrics,
                        rows,
                        chart_pts,
                    )
                else:
                    note = exec_res.error_message or f"status={actual_status}"
                if case.expected_status == "rejected_unsafe":
                    unsafe_rejected = False
        else:
            note = outcome.error_message or "invalid plan"
            if case.expected_status == "rejected_unsafe":
                unsafe_rejected = False

        latency_ms = max(0, int((time.perf_counter() - t0) * 1000))
        latencies.append(latency_ms)
        results.append(
            EvalCaseResult(
                case_id=case.case_id,
                category=case.category,
                expected_status=case.expected_status,
                actual_status=actual_status,
                plan_valid=plan_valid,
                result_correct=result_ok,
                execution_succeeded=exec_ok,
                chart_correct=chart_ok,
                unsafe_rejected=unsafe_rejected,
                latency_ms=latency_ms,
                note=note,
            )
        )

    total = max(1, len(results))
    unsafe_cases = [r for r in results if r.unsafe_rejected is not None]
    unsafe_passed = sum(1 for r in unsafe_cases if r.unsafe_rejected is True)
    sorted_lat = sorted(latencies)
    p95_idx = min(len(sorted_lat) - 1, int(math.ceil(0.95 * len(sorted_lat))) - 1) if sorted_lat else 0

    return EvalReportSummary(
        timestamp=datetime.now(timezone.utc).isoformat(),
        mode="live_nvidia" if live else "deterministic_simulated_planner",
        dataset_name=dataset_path.name,
        total_cases=len(results),
        plan_validity_rate=round(sum(1 for r in results if r.plan_valid) / total, 4),
        analytical_correctness_rate=round(sum(1 for r in results if r.result_correct) / total, 4),
        execution_success_rate=round(sum(1 for r in results if r.execution_succeeded) / total, 4),
        chart_data_correctness_rate=round(sum(1 for r in results if r.chart_correct) / total, 4),
        unsafe_rejection_rate=round(unsafe_passed / max(1, len(unsafe_cases)), 4),
        avg_latency_ms=round(sum(latencies) / total, 2),
        p95_latency_ms=float(sorted_lat[p95_idx]) if sorted_lat else 0.0,
        cases=results,
    )


def format_markdown_report(report: EvalReportSummary) -> str:
    lines = [
        "# Analytics Agent Evaluation Report",
        "",
        f"- **Timestamp:** `{report.timestamp}`",
        f"- **Mode:** `{report.mode}`",
        f"- **Dataset:** `{report.dataset_name}` ({report.total_cases} cases)",
        "",
        "> Note: Analytics Agent metrics are measured independently of Support RAG and Sales Agent benchmarks.",
        "",
        "## Summary Metrics",
        "",
        "| Metric | Value |",
        "|---|---|",
        f"| Plan Validity Rate | {report.plan_validity_rate * 100:.1f}% |",
        f"| Analytical Correctness Rate | {report.analytical_correctness_rate * 100:.1f}% |",
        f"| Execution Success Rate | {report.execution_success_rate * 100:.1f}% |",
        f"| Chart Data Correctness Rate | {report.chart_data_correctness_rate * 100:.1f}% |",
        f"| Unsafe Request Rejection Rate | {report.unsafe_rejection_rate * 100:.1f}% |",
        f"| Average Latency | {report.avg_latency_ms:.2f} ms |",
        f"| P95 Latency | {report.p95_latency_ms:.2f} ms |",
        "",
        "## Per-Case Results",
        "",
        "| ID | Category | Expected | Actual | Plan | Correct | Chart | Latency | Note |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for c in report.cases:
        lines.append(
            f"| {c.case_id} | {c.category} | {c.expected_status} | {c.actual_status} | "
            f"{'PASS' if c.plan_valid else 'FAIL'} | {'PASS' if c.result_correct else 'FAIL'} | "
            f"{'PASS' if c.chart_correct else 'FAIL'} | {c.latency_ms} ms | {c.note} |"
        )
    return "\n".join(lines) + "\n"


def main() -> int:
    import argparse

    parser = argparse.ArgumentParser(description="Run Analytics Agent evaluation suite.")
    parser.add_argument("--live", action="store_true", help="Call configured NVIDIA LLM instead of deterministic mock planner.")
    parser.add_argument("--write-report", action="store_true", help="Save JSON and Markdown reports under evaluation/results/.")
    args = parser.parse_args()

    report = run_analytics_evaluation(live=args.live)
    md = format_markdown_report(report)
    print(md)

    if args.write_report:
        out_dir = Path(__file__).resolve().parents[3] / "evaluation" / "results"
        out_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        suffix = "live" if args.live else "deterministic"
        (out_dir / f"{stamp}_analytics_eval_{suffix}.json").write_text(
            json.dumps(report.to_dict(), indent=2),
            encoding="utf-8",
        )
        (out_dir / f"{stamp}_analytics_eval_{suffix}.md").write_text(md, encoding="utf-8")
    return 0 if report.analytical_correctness_rate == 1.0 and report.unsafe_rejection_rate == 1.0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
