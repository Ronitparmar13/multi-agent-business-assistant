from __future__ import annotations

from evaluation.analytics_agent.demo import run_demo
from evaluation.analytics_agent.runner import format_markdown_report, run_analytics_evaluation


def test_analytics_evaluation_suite_deterministic_ground_truth() -> None:
    report = run_analytics_evaluation(live=False)
    assert report.total_cases == 18
    assert report.plan_validity_rate == 1.0, format_markdown_report(report)
    assert report.analytical_correctness_rate == 1.0, format_markdown_report(report)
    assert report.execution_success_rate == 1.0, format_markdown_report(report)
    assert report.chart_data_correctness_rate == 1.0, format_markdown_report(report)
    assert report.unsafe_rejection_rate == 1.0, format_markdown_report(report)


def test_analytics_end_to_end_ten_step_demo() -> None:
    summary = run_demo()
    assert summary["xlsx_sheet_selected"] == "Sales_Transactions"
    assert summary["profile_rows"] == 18
    assert summary["profile_duplicates"] == 1
    assert summary["query_status"] == "success"
    assert summary["query_plan_operation"] == "time_series"
    assert summary["table_rows"] == 6
    assert summary["chart_type"] == "line"
    assert summary["chart_points"] == 6
    assert summary["unsafe_status"] == "rejected_unsafe"
    assert summary["unsafe_handoff_required"] is True
    assert summary["history_count"] == 1
