"""Deterministic executor translating validated AnalysisPlan into pandas outputs.

All numerical summaries are synthesized strictly from calculated pandas results
so figures, rankings, and correlations can never be hallucinated.
"""

from __future__ import annotations

import time

import pandas as pd

from app.agents.analytics_agent.chart_builder import build_chart_spec
from app.agents.analytics_agent.profiling import (
    prepare_dataframe_for_analytics,
    to_json_scalar,
)
from app.agents.analytics_agent.schemas import (
    AnalysisPlan,
    SandboxResult,
    ScalarValue,
    TableResult,
)
from app.tools.analytics.operations import (
    OperationOutput,
    PlanExecutionError,
    execute_operation,
)
from app.tools.analytics.validation import AnalyticsLimits


def _paginate_dataframe(
    df: pd.DataFrame,
    *,
    page: int,
    page_size: int,
    max_result_rows: int,
) -> TableResult:
    capped_df = df.head(max_result_rows)
    total_rows = int(len(df))
    safe_size = max(1, min(200, int(page_size)))
    safe_page = max(1, int(page))
    start = (safe_page - 1) * safe_size
    end = start + safe_size
    sliced = capped_df.iloc[start:end]
    columns = list(df.columns)
    rows: list[dict[str, ScalarValue]] = [
        {col: to_json_scalar(rec.get(col)) for col in columns}
        for rec in sliced.to_dict(orient="records")
    ]
    return TableResult(
        columns=columns,
        rows=rows,
        total_rows=total_rows,
        page=safe_page,
        page_size=safe_size,
        truncated=total_rows > max_result_rows,
    )


def _build_factual_summary(plan: AnalysisPlan, output: OperationOutput) -> str:
    op = plan.operation
    rows_analyzed = output.rows_analyzed
    rows_filtered = output.rows_after_filter

    if rows_filtered == 0 and op not in {"summary", "missing_values"}:
        return (
            f"No rows out of {rows_analyzed:,} matched the applied filter criteria."
        )

    if op == "summary":
        m = output.metrics
        return (
            f"Dataset contains {m.get('row_count', rows_filtered):,} rows across "
            f"{m.get('column_count', 0)} columns, with "
            f"{m.get('missing_cell_count', 0):,} missing cell(s) and "
            f"{m.get('duplicate_row_count', 0):,} exact duplicate row(s)."
        )

    if op == "aggregate":
        parts = [f"{k.label} is {k.formatted_value}" for k in output.kpis[:4]]
        return (
            f"Across {rows_filtered:,} matching row(s) (of {rows_analyzed:,} total): "
            + "; ".join(parts)
            + "."
        )

    if op in {"group_aggregate", "compare", "top_n"}:
        if output.result_df.empty:
            return "No groups were produced for this analysis."
        metric_col = output.metrics.get("primary_metric") or output.suggested_y
        lead_row = output.result_df.iloc[0]
        if output.suggested_x and output.suggested_x in output.result_df.columns and metric_col in output.result_df.columns:
            lead_name = to_json_scalar(lead_row[output.suggested_x])
            lead_val = to_json_scalar(lead_row[metric_col])
            return (
                f"Computed {len(output.result_df)} ranked result(s) across {rows_filtered:,} row(s). "
                f"Highest entry is '{lead_name}' with {metric_col.replace('_', ' ')} = {lead_val}."
            )
        return (
            f"Returned {len(output.result_df)} ranked row(s) from {rows_filtered:,} matching row(s)."
        )

    if op == "time_series":
        period_count = output.metrics.get("period_count", len(output.result_df))
        interval = output.metrics.get("interval", "period")
        kpi_bits = [f"{k.label}: {k.formatted_value}" for k in output.kpis[1:3]]
        tail = (" " + "; ".join(kpi_bits) + ".") if kpi_bits else ""
        return (
            f"Calculated {interval}-level trend across {period_count} period(s) "
            f"from {rows_filtered:,} row(s).{tail}"
        )

    if op == "correlation":
        pairs = output.metrics.get("pairs", [])
        if pairs and pairs[0].get("pearson_r") is not None:
            top = pairs[0]
            return (
                f"Strongest linear relationship is between '{top['column_x']}' and "
                f"'{top['column_y']}' (Pearson r = {top['pearson_r']:.3f}, {top['strength']}, "
                f"n = {top['paired_rows']:,} paired rows). Correlation does not prove causation."
            )
        return "Correlation could not be determined due to constant or insufficient numeric values."

    if op == "missing_values":
        total = output.metrics.get("total_missing_cells", 0)
        cols = output.metrics.get("columns_with_missing", 0)
        if total == 0:
            return f"No missing values were found across {len(output.result_df)} checked column(s)."
        top = output.result_df.iloc[0]
        return (
            f"Found {total:,} missing cell(s) across {cols} column(s). "
            f"Highest missing count is in '{top['column']}' "
            f"({int(top['missing_count']):,} missing, {float(top['missing_pct']):.1f}%)."
        )

    if op == "distribution":
        col = output.metrics.get("column", "metric")
        kpi_bits = [f"{k.label}: {k.formatted_value}" for k in output.kpis[:4]]
        return f"Distribution of '{col}' across {rows_filtered:,} row(s): " + ", ".join(kpi_bits) + "."

    if op == "anomaly_detection":
        count = output.metrics.get("anomaly_count", 0)
        method = str(output.metrics.get("method", "iqr")).upper()
        if count == 0:
            return f"No statistical anomalies detected using the {method} method."
        return (
            f"Detected {count} unusual value(s) using the {method} method "
            f"(normal range: {output.metrics.get('lower_bound')} to {output.metrics.get('upper_bound')})."
        )

    if op == "distinct_counts":
        distinct = output.metrics.get("distinct_count", 0)
        if not output.result_df.empty:
            top_col = output.result_df.columns[0]
            top_val = to_json_scalar(output.result_df.iloc[0][top_col])
            top_cnt = int(output.result_df.iloc[0]["count"])
            return (
                f"Found {distinct:,} distinct value(s) in '{top_col}'. "
                f"Most frequent is '{top_val}' ({top_cnt:,} row(s))."
            )
        return f"Found {distinct:,} distinct value(s)."

    if op == "filter_rows":
        return f"Found {rows_filtered:,} row(s) matching the requested filter criteria."

    return f"Completed '{op}' across {rows_filtered:,} row(s)."


def execute_validated_plan(
    df: pd.DataFrame,
    plan: AnalysisPlan,
    *,
    limits: AnalyticsLimits,
    table_page: int = 1,
    table_page_size: int = 25,
) -> SandboxResult:
    """Execute a validated ``AnalysisPlan`` deterministically without arbitrary code."""
    started = time.perf_counter()
    try:
        prepared_df, type_map = prepare_dataframe_for_analytics(df)
        output = execute_operation(
            prepared_df,
            plan,
            type_map,
            max_result_rows=limits.max_result_rows,
        )
        chart, chart_warnings = build_chart_spec(
            output.result_df,
            plan,
            raw_df=prepared_df if plan.operation == "correlation" else None,
            suggested_chart_type=output.suggested_chart_type,
            suggested_x=output.suggested_x,
            suggested_y=output.suggested_y,
            suggested_title=output.suggested_title,
            max_points=limits.max_chart_points,
        )
        table = (
            _paginate_dataframe(
                output.result_df,
                page=table_page,
                page_size=table_page_size,
                max_result_rows=limits.max_result_rows,
            )
            if plan.include_table
            else None
        )
        summary = _build_factual_summary(plan, output)
        elapsed_ms = max(0, int((time.perf_counter() - started) * 1000))
        all_warnings = list(dict.fromkeys([*output.warnings, *chart_warnings]))[:20]

        return SandboxResult(
            ok=True,
            summary=summary,
            kpis=output.kpis,
            table=table,
            chart=chart,
            metrics=output.metrics,
            columns_used=output.columns_used,
            rows_analyzed=output.rows_analyzed,
            rows_after_filter=output.rows_after_filter,
            warnings=all_warnings,
            execution_ms=elapsed_ms,
        )
    except PlanExecutionError as exc:
        elapsed_ms = max(0, int((time.perf_counter() - started) * 1000))
        return SandboxResult(
            ok=False,
            execution_ms=elapsed_ms,
            error_code=exc.code,
            error_message=str(exc),
        )
    except Exception:
        elapsed_ms = max(0, int((time.perf_counter() - started) * 1000))
        return SandboxResult(
            ok=False,
            execution_ms=elapsed_ms,
            error_code="execution_failed",
            error_message="Analytics execution failed safely without exposing internal details.",
        )
