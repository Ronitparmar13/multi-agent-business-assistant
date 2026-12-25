"""Allowlisted deterministic pandas analytical operations.

Security boundary:
- Only explicitly implemented operations, aggregations, and filter operators
  may run.
- Zero ``eval()``, ``exec()``, ``compile()``, dynamic imports, ``df.query()``,
  ``df.eval()``, arbitrary ``getattr()`` method dispatch, or lambdas from user/
  model inputs.
- Every referenced column is verified against the loaded DataFrame schema.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd

from app.agents.analytics_agent.profiling import (
    to_json_scalar,
    try_coerce_datetime,
    try_coerce_numeric,
)
from app.agents.analytics_agent.schemas import (
    AggregationSpec,
    AnalysisPlan,
    ChartType,
    DateInterval,
    FilterClause,
    InferredColumnType,
    KPIItem,
    ScalarValue,
)

ALLOWED_AGG_FUNCS = frozenset(
    {"count", "sum", "mean", "median", "min", "max", "std", "nunique"}
)


class PlanExecutionError(ValueError):
    """Raised when a validated plan cannot execute safely against the dataset."""

    def __init__(self, message: str, *, code: str = "plan_execution_error") -> None:
        super().__init__(message)
        self.code = code


@dataclass
class OperationOutput:
    """Computed pandas output before pagination, chart serialization, and summary."""

    result_df: pd.DataFrame
    kpis: list[KPIItem] = field(default_factory=list)
    metrics: dict[str, Any] = field(default_factory=dict)
    columns_used: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    suggested_chart_type: ChartType = "none"
    suggested_x: str | None = None
    suggested_y: str | None = None
    suggested_title: str | None = None
    rows_analyzed: int = 0
    rows_after_filter: int = 0


def _format_number(value: ScalarValue) -> str:
    if value is None:
        return "N/A"
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, int):
        return f"{value:,}"
    if isinstance(value, float):
        if abs(value) >= 1000:
            return f"{value:,.2f}"
        if value == int(value):
            return f"{int(value):,}"
        return f"{value:.2f}"
    return str(value)


def _agg_output_name(spec: AggregationSpec) -> str:
    if spec.alias:
        return spec.alias
    if spec.func == "count" and not spec.column:
        return "row_count"
    return f"{spec.func}_{spec.column}"


def _require_column(column: str, available: set[str], *, context: str) -> str:
    if column not in available:
        raise PlanExecutionError(
            f"Column '{column}' referenced in {context} does not exist in dataset.",
            code="unknown_column",
        )
    return column


def _require_numeric(
    df: pd.DataFrame,
    column: str,
    type_map: dict[str, InferredColumnType],
) -> pd.Series:
    if type_map.get(column) == "numeric" and pd.api.types.is_numeric_dtype(df[column]):
        return pd.to_numeric(df[column], errors="coerce")
    coerced, _ = try_coerce_numeric(df[column])
    if coerced is None:
        raise PlanExecutionError(
            f"Column '{column}' is not numeric and cannot be used for this calculation.",
            code="invalid_column_type",
        )
    return coerced


def _require_datetime(
    df: pd.DataFrame,
    column: str,
    type_map: dict[str, InferredColumnType],
) -> pd.Series:
    if type_map.get(column) == "datetime" and pd.api.types.is_datetime64_any_dtype(df[column]):
        return df[column]
    coerced, _ = try_coerce_datetime(df[column])
    if coerced is None:
        raise PlanExecutionError(
            f"Column '{column}' is not a valid date/datetime column.",
            code="invalid_column_type",
        )
    return coerced


def _apply_single_filter(df: pd.DataFrame, clause: FilterClause, type_map: dict[str, InferredColumnType]) -> pd.Series:
    col = clause.column
    series = df[col]
    op = clause.op
    val = clause.value

    if op == "is_null":
        return series.isna()
    if op == "is_not_null":
        return series.notna()

    if op in {"contains", "not_contains"}:
        needle = str(val)
        mask = series.astype(str).str.contains(needle, case=False, na=False, regex=False)
        return mask if op == "contains" else ~mask

    col_type = type_map.get(col)
    if op in {"gt", "gte", "lt", "lte"}:
        if col_type == "datetime":
            dt_series = _require_datetime(df, col, type_map)
            dt_val = pd.to_datetime(val, errors="coerce")
            if pd.isna(dt_val):
                raise PlanExecutionError(
                    f"Filter value for datetime column '{col}' is not a valid date.",
                    code="invalid_filter_value",
                )
            if op == "gt":
                return dt_series > dt_val
            if op == "gte":
                return dt_series >= dt_val
            if op == "lt":
                return dt_series < dt_val
            return dt_series <= dt_val

        num_series = _require_numeric(df, col, type_map)
        try:
            num_val = float(val)  # type: ignore[arg-type]
        except (TypeError, ValueError) as exc:
            raise PlanExecutionError(
                f"Filter value for numeric column '{col}' must be numeric.",
                code="invalid_filter_value",
            ) from exc
        if not math.isfinite(num_val):
            raise PlanExecutionError("Filter value must be finite.", code="invalid_filter_value")
        if op == "gt":
            return num_series > num_val
        if op == "gte":
            return num_series >= num_val
        if op == "lt":
            return num_series < num_val
        return num_series <= num_val

    if op in {"eq", "neq"}:
        if col_type == "numeric" and isinstance(val, (int, float)) and not isinstance(val, bool):
            mask = pd.to_numeric(series, errors="coerce") == float(val)
        elif col_type == "datetime" and isinstance(val, str):
            dt_val = pd.to_datetime(val, errors="coerce")
            if pd.isna(dt_val):
                mask = series.astype(str).str.strip().str.lower() == val.strip().lower()
            else:
                dt_series = _require_datetime(df, col, type_map)
                mask = dt_series.dt.date == dt_val.date()
        elif isinstance(val, str):
            mask = series.notna() & (series.astype(str).str.strip().str.lower() == val.strip().lower())
        else:
            mask = series == val
        return mask if op == "eq" else ~mask

    if op in {"in", "not_in"}:
        values_list = val if isinstance(val, list) else []
        if col_type == "numeric" and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in values_list):
            num_targets = [float(v) for v in values_list]
            mask = pd.to_numeric(series, errors="coerce").isin(num_targets)
        else:
            str_targets = {str(v).strip().lower() for v in values_list if v is not None}
            mask = series.notna() & series.astype(str).str.strip().str.lower().isin(str_targets)
        return mask if op == "in" else ~mask

    raise PlanExecutionError(f"Unsupported filter operator '{op}'.", code="unsupported_operator")


def apply_filters(
    df: pd.DataFrame,
    filters: list[FilterClause],
    type_map: dict[str, InferredColumnType],
) -> tuple[pd.DataFrame, list[str]]:
    """Apply validated allowlisted filter predicates using explicit masks."""
    if not filters:
        return df, []
    available = set(df.columns)
    cols_used: list[str] = []
    combined = pd.Series(True, index=df.index)
    for clause in filters:
        _require_column(clause.column, available, context="filter")
        cols_used.append(clause.column)
        combined = combined & _apply_single_filter(df, clause, type_map).fillna(False)
    return df.loc[combined].copy(), cols_used


def _compute_single_agg(
    df: pd.DataFrame,
    spec: AggregationSpec,
    type_map: dict[str, InferredColumnType],
) -> ScalarValue:
    if spec.func not in ALLOWED_AGG_FUNCS:
        raise PlanExecutionError(f"Unsupported aggregation '{spec.func}'.", code="unsupported_aggregation")
    if spec.func == "count":
        if spec.column is None:
            return int(len(df))
        return int(df[spec.column].notna().sum())
    assert spec.column is not None
    if spec.func == "nunique":
        return int(df[spec.column].dropna().nunique())
    num_s = _require_numeric(df, spec.column, type_map).dropna()
    if num_s.empty:
        return None
    if spec.func == "sum":
        return to_json_scalar(num_s.sum())
    if spec.func == "mean":
        return to_json_scalar(num_s.mean())
    if spec.func == "median":
        return to_json_scalar(num_s.median())
    if spec.func == "min":
        return to_json_scalar(num_s.min())
    if spec.func == "max":
        return to_json_scalar(num_s.max())
    if spec.func == "std":
        return to_json_scalar(num_s.std()) if len(num_s) > 1 else 0.0
    raise PlanExecutionError(f"Unsupported aggregation '{spec.func}'.", code="unsupported_aggregation")


def _compute_grouped_agg_df(
    df: pd.DataFrame,
    group_cols: list[str],
    aggs: list[AggregationSpec],
    type_map: dict[str, InferredColumnType],
) -> tuple[pd.DataFrame, list[str]]:
    """Compute grouped aggregations using explicit allowlisted pandas reductions."""
    working = df.copy()
    cols_used: list[str] = list(group_cols)

    # Pre-coerce numeric columns needed by numeric aggregations.
    for spec in aggs:
        if spec.column is not None:
            cols_used.append(spec.column)
            if spec.func in {"sum", "mean", "median", "min", "max", "std"}:
                working[spec.column] = _require_numeric(working, spec.column, type_map)

    grouped = working.groupby(group_cols, dropna=False, observed=True)
    result = pd.DataFrame()

    for spec in aggs:
        out_col = _agg_output_name(spec)
        # Prevent column name collisions between group key and alias.
        if out_col in group_cols:
            out_col = f"{out_col}_value"
        if out_col in result.columns:
            idx = 2
            while f"{out_col}_{idx}" in result.columns:
                idx += 1
            out_col = f"{out_col}_{idx}"

        if spec.func == "count":
            if spec.column is None:
                series_res = grouped.size()
            else:
                series_res = grouped[spec.column].count()
        elif spec.func == "sum":
            series_res = grouped[spec.column].sum(min_count=1)
        elif spec.func == "mean":
            series_res = grouped[spec.column].mean()
        elif spec.func == "median":
            series_res = grouped[spec.column].median()
        elif spec.func == "min":
            series_res = grouped[spec.column].min()
        elif spec.func == "max":
            series_res = grouped[spec.column].max()
        elif spec.func == "std":
            series_res = grouped[spec.column].std()
        elif spec.func == "nunique":
            series_res = grouped[spec.column].nunique(dropna=True)
        else:
            raise PlanExecutionError(f"Unsupported aggregation '{spec.func}'.", code="unsupported_aggregation")
        result[out_col] = series_res

    result = result.reset_index()
    # Replace NaN group keys with "(missing)" label for clean display and JSON safety.
    for gcol in group_cols:
        result[gcol] = result[gcol].apply(
            lambda v: "(missing)" if v is None or (isinstance(v, float) and math.isnan(v)) else v
        )
    return result, list(dict.fromkeys(cols_used))


def _bucket_datetime(dt_series: pd.Series, interval: DateInterval) -> pd.Series:
    if interval == "day":
        return dt_series.dt.strftime("%Y-%m-%d")
    if interval == "week":
        # Monday-aligned ISO week start date string for chronological sorting.
        return dt_series.dt.to_period("W-SUN").dt.start_time.dt.strftime("%Y-%m-%d")
    if interval == "month":
        return dt_series.dt.strftime("%Y-%m")
    if interval == "quarter":
        return dt_series.dt.to_period("Q").astype(str)
    if interval == "year":
        return dt_series.dt.strftime("%Y")
    raise PlanExecutionError(f"Unsupported date interval '{interval}'.", code="invalid_plan")


def _sort_result_df(result_df: pd.DataFrame, plan: AnalysisPlan, default_col: str | None = None) -> pd.DataFrame:
    if plan.sort_by is not None and plan.sort_by.column in result_df.columns:
        ascending = plan.sort_by.direction == "asc"
        return result_df.sort_values(
            by=plan.sort_by.column,
            ascending=ascending,
            na_position="last",
            kind="mergesort",
        )
    if default_col and default_col in result_df.columns:
        direction = plan.sort_by.direction if plan.sort_by else "desc"
        return result_df.sort_values(
            by=default_col,
            ascending=(direction == "asc"),
            na_position="last",
            kind="mergesort",
        )
    return result_df


def _validate_referenced_columns(plan: AnalysisPlan, available: set[str]) -> None:
    for f in plan.filters:
        _require_column(f.column, available, context="filters")
    for col in plan.group_by:
        _require_column(col, available, context="group_by")
    for agg in plan.aggregations:
        if agg.column is not None:
            _require_column(agg.column, available, context="aggregations")
    for col in plan.target_columns:
        _require_column(col, available, context="target_columns")
    if plan.date_column is not None:
        _require_column(plan.date_column, available, context="date_column")


def execute_operation(
    df: pd.DataFrame,
    plan: AnalysisPlan,
    type_map: dict[str, InferredColumnType],
    *,
    max_result_rows: int = 500,
) -> OperationOutput:
    """Execute one validated ``AnalysisPlan`` against a prepared DataFrame."""
    if plan.intent_status != "ready" or plan.operation is None:
        raise PlanExecutionError("Plan is not ready for execution.", code="plan_not_ready")

    available = set(df.columns)
    _validate_referenced_columns(plan, available)

    rows_analyzed = int(len(df))
    filtered_df, filter_cols = apply_filters(df, plan.filters, type_map)
    rows_after_filter = int(len(filtered_df))
    warnings: list[str] = []
    cols_used: list[str] = list(filter_cols)
    op = plan.operation
    row_cap = min(max(1, plan.limit), max_result_rows)

    if rows_after_filter == 0 and op not in {"missing_values", "summary"}:
        warnings.append("No rows matched the specified filter criteria.")
        return OperationOutput(
            result_df=pd.DataFrame(columns=list(df.columns[: min(5, len(df.columns))])),
            kpis=[KPIItem(label="Matching Rows", value=0, formatted_value="0")],
            metrics={"rows_after_filter": 0},
            columns_used=list(dict.fromkeys(cols_used)),
            warnings=warnings,
            rows_analyzed=rows_analyzed,
            rows_after_filter=0,
        )

    if op == "summary":
        records: list[dict[str, Any]] = []
        numeric_cols = [c for c, t in type_map.items() if t == "numeric"]
        for col in filtered_df.columns:
            s = filtered_df[col]
            nulls = int(s.isna().sum())
            entry: dict[str, Any] = {
                "column": col,
                "type": type_map.get(col, "text"),
                "non_null": int(rows_after_filter - nulls),
                "missing": nulls,
                "missing_pct": round((nulls / rows_after_filter) * 100.0, 2) if rows_after_filter else 0.0,
                "distinct": int(s.dropna().nunique()),
                "mean": None,
                "median": None,
                "std": None,
                "min": None,
                "max": None,
            }
            if type_map.get(col) == "numeric":
                num_s = _require_numeric(filtered_df, col, type_map).dropna()
                if not num_s.empty:
                    entry["mean"] = to_json_scalar(num_s.mean())
                    entry["median"] = to_json_scalar(num_s.median())
                    entry["std"] = to_json_scalar(num_s.std()) if len(num_s) > 1 else 0.0
                    entry["min"] = to_json_scalar(num_s.min())
                    entry["max"] = to_json_scalar(num_s.max())
            records.append(entry)
        result_df = pd.DataFrame(records)
        missing_total = int(filtered_df.isna().sum().sum()) if rows_after_filter else 0
        dup_count = int(filtered_df.duplicated().sum()) if rows_after_filter else 0
        kpis = [
            KPIItem(label="Rows", value=rows_after_filter, formatted_value=_format_number(rows_after_filter)),
            KPIItem(label="Columns", value=int(len(filtered_df.columns)), formatted_value=_format_number(len(filtered_df.columns))),
            KPIItem(label="Missing Cells", value=missing_total, formatted_value=_format_number(missing_total)),
            KPIItem(label="Duplicate Rows", value=dup_count, formatted_value=_format_number(dup_count)),
        ]
        return OperationOutput(
            result_df=result_df,
            kpis=kpis,
            metrics={
                "row_count": rows_after_filter,
                "column_count": int(len(filtered_df.columns)),
                "missing_cell_count": missing_total,
                "duplicate_row_count": dup_count,
                "numeric_columns": numeric_cols,
            },
            columns_used=list(filtered_df.columns),
            warnings=warnings,
            suggested_chart_type="bar" if missing_total > 0 else "none",
            suggested_x="column" if missing_total > 0 else None,
            suggested_y="missing" if missing_total > 0 else None,
            suggested_title="Missing Values by Column" if missing_total > 0 else None,
            rows_analyzed=rows_analyzed,
            rows_after_filter=rows_after_filter,
        )

    if op == "aggregate":
        aggs = plan.aggregations or [AggregationSpec(func="count", alias="row_count")]
        kpis: list[KPIItem] = []
        metrics: dict[str, Any] = {}
        table_rows: list[dict[str, Any]] = []
        for spec in aggs:
            if spec.column is not None:
                cols_used.append(spec.column)
            val = _compute_single_agg(filtered_df, spec, type_map)
            label_name = _agg_output_name(spec)
            pretty = label_name.replace("_", " ").title()
            kpis.append(
                KPIItem(
                    label=pretty,
                    value=val,
                    formatted_value=_format_number(val),
                    column=spec.column,
                    aggregation=spec.func,
                )
            )
            metrics[label_name] = val
            table_rows.append(
                {
                    "metric": pretty,
                    "operation": spec.func,
                    "column": spec.column or "*",
                    "value": val,
                }
            )
        return OperationOutput(
            result_df=pd.DataFrame(table_rows),
            kpis=kpis,
            metrics=metrics,
            columns_used=list(dict.fromkeys(cols_used)),
            warnings=warnings,
            suggested_chart_type="none",
            rows_analyzed=rows_analyzed,
            rows_after_filter=rows_after_filter,
        )

    if op in {"group_aggregate", "compare"}:
        if not plan.group_by:
            raise PlanExecutionError(
                f"Operation '{op}' requires at least one group_by column.",
                code="invalid_plan",
            )
        aggs = plan.aggregations or [AggregationSpec(func="count", alias="row_count")]
        result_df, used = _compute_grouped_agg_df(filtered_df, plan.group_by, aggs, type_map)
        cols_used.extend(used)

        primary_metric = [c for c in result_df.columns if c not in plan.group_by][0]
        if op == "compare" and pd.api.types.is_numeric_dtype(result_df[primary_metric]):
            total_val = float(result_df[primary_metric].dropna().sum())
            if math.isfinite(total_val) and total_val != 0:
                result_df["share_pct"] = (result_df[primary_metric] / total_val * 100.0).round(2)
            mean_val = float(result_df[primary_metric].dropna().mean()) if not result_df[primary_metric].dropna().empty else 0.0
            if math.isfinite(mean_val):
                result_df["diff_from_avg"] = (result_df[primary_metric] - mean_val).round(2)

        result_df = _sort_result_df(result_df, plan, default_col=primary_metric)
        if len(result_df) > row_cap:
            warnings.append(f"Result truncated to top {row_cap} of {len(result_df)} groups.")
            result_df = result_df.head(row_cap)

        kpis = []

        if not result_df.empty:
            top_row = result_df.iloc[0]
            top_label = str(top_row[plan.group_by[0]])
            top_val = to_json_scalar(top_row[primary_metric])

            kpis.append(
                KPIItem(
                    label="Top Group",
                    value=top_label,
                    formatted_value=top_label,
                    column=plan.group_by[0],
                )
            )
            kpis.append(
                KPIItem(
                    label=primary_metric.replace("_", " ").title(),
                    value=top_val,
                    formatted_value=_format_number(top_val),
                    column=primary_metric,
                )
            )
            kpis.append(
                KPIItem(
                    label="Groups Returned",
                    value=int(len(result_df)),
                    formatted_value=str(len(result_df)),
                )
            )

        # Add overall aggregate KPIs using all filtered rows,
        # independently of the department-level grouping.
        for spec in aggs:
            if spec.func != "mean" or spec.column is None:
                continue

            overall_value = _compute_single_agg(
                filtered_df,
                spec,
                type_map,
            )

            if overall_value is None:
                continue

            column_label = spec.column.replace("_", " ").title()

            kpis.append(
                KPIItem(
                    label=f"Overall Avg {column_label}",
                    value=overall_value,
                    formatted_value=_format_number(overall_value),
                    column=spec.column,
                    aggregation="mean",
                )
            )

        return OperationOutput(
            result_df=result_df,
            kpis=kpis,
            metrics={"group_count": int(len(result_df)), "primary_metric": primary_metric},
            columns_used=list(dict.fromkeys(cols_used)),
            warnings=warnings,
            suggested_chart_type="bar",
            suggested_x=plan.group_by[0],
            suggested_y=primary_metric,
            suggested_title=f"{primary_metric.replace('_', ' ').title()} by {plan.group_by[0].replace('_', ' ').title()}",
            rows_analyzed=rows_analyzed,
            rows_after_filter=rows_after_filter,
        )

    if op == "top_n":
        n = min(plan.top_n or plan.limit or 5, max_result_rows)
        if plan.group_by:
            aggs = plan.aggregations or [AggregationSpec(func="count", alias="row_count")]
            result_df, used = _compute_grouped_agg_df(filtered_df, plan.group_by, aggs, type_map)
            cols_used.extend(used)
            primary_metric = [c for c in result_df.columns if c not in plan.group_by][0]
            result_df = _sort_result_df(result_df, plan, default_col=primary_metric).head(n)
            x_col = plan.group_by[0]
            y_col = primary_metric
        else:
            sort_col = plan.sort_by.column if plan.sort_by else (plan.target_columns[0] if plan.target_columns else None)
            if not sort_col or sort_col not in filtered_df.columns:
                numeric_cols = [c for c, t in type_map.items() if t == "numeric"]
                if not numeric_cols:
                    raise PlanExecutionError("top_n requires a numeric sort column or group_by.", code="invalid_plan")
                sort_col = numeric_cols[0]
            cols_used.append(sort_col)
            select_cols = list(dict.fromkeys(plan.target_columns or list(filtered_df.columns[: min(8, len(filtered_df.columns))])))
            if sort_col not in select_cols:
                select_cols.append(sort_col)
            cols_used.extend(select_cols)
            working = filtered_df[select_cols].copy()
            ascending = plan.sort_by.direction == "asc" if plan.sort_by else False
            result_df = working.sort_values(by=sort_col, ascending=ascending, na_position="last", kind="mergesort").head(n)
            x_col = select_cols[0] if select_cols[0] != sort_col else None
            y_col = sort_col

        kpis = []
        if not result_df.empty and y_col in result_df.columns:
            lead_val = to_json_scalar(result_df.iloc[0][y_col])
            kpis.append(KPIItem(label=f"#1 {y_col.replace('_', ' ').title()}", value=lead_val, formatted_value=_format_number(lead_val), column=y_col))
            if x_col and x_col in result_df.columns:
                top_name = str(to_json_scalar(result_df.iloc[0][x_col]))
                kpis.insert(0, KPIItem(label="Leader", value=top_name, formatted_value=top_name, column=x_col))

        return OperationOutput(
            result_df=result_df,
            kpis=kpis,
            metrics={"top_n": n, "rows_returned": int(len(result_df))},
            columns_used=list(dict.fromkeys(cols_used)),
            warnings=warnings,
            suggested_chart_type="bar" if x_col else "none",
            suggested_x=x_col,
            suggested_y=y_col,
            suggested_title=f"Top {n} by {y_col.replace('_', ' ').title()}",
            rows_analyzed=rows_analyzed,
            rows_after_filter=rows_after_filter,
        )

    if op == "filter_rows":
        cols = list(dict.fromkeys(plan.target_columns)) if plan.target_columns else list(filtered_df.columns[: min(12, len(filtered_df.columns))])
        cols_used.extend(cols)
        result_df = filtered_df[cols].copy()
        if plan.sort_by and plan.sort_by.column in result_df.columns:
            result_df = _sort_result_df(result_df, plan)
        if len(result_df) > row_cap:
            warnings.append(f"Showing {row_cap} of {len(result_df)} matching rows.")
            result_df = result_df.head(row_cap)
        kpis = [KPIItem(label="Matching Rows", value=rows_after_filter, formatted_value=_format_number(rows_after_filter))]
        return OperationOutput(
            result_df=result_df,
            kpis=kpis,
            metrics={"matching_rows": rows_after_filter},
            columns_used=list(dict.fromkeys(cols_used)),
            warnings=warnings,
            rows_analyzed=rows_analyzed,
            rows_after_filter=rows_after_filter,
        )

    if op == "time_series":
        date_col = plan.date_column
        if not date_col:
            dt_cols = [c for c, t in type_map.items() if t == "datetime"]
            if not dt_cols:
                raise PlanExecutionError("time_series requires a datetime column.", code="invalid_column_type")
            date_col = dt_cols[0]
        interval: DateInterval = plan.date_interval or "month"
        dt_series = _require_datetime(filtered_df, date_col, type_map)
        working = filtered_df.copy()
        working["_period"] = _bucket_datetime(dt_series, interval)
        null_dates = int(working["_period"].isna().sum())
        if null_dates:
            warnings.append(f"Excluded {null_dates} row(s) with missing/unparseable dates in '{date_col}'.")
        working = working.loc[working["_period"].notna()].copy()
        if working.empty:
            raise PlanExecutionError(f"Column '{date_col}' has no valid dates after filtering.", code="empty_after_filter")

        aggs = plan.aggregations or [AggregationSpec(func="count", alias="row_count")]
        result_df, used = _compute_grouped_agg_df(working, ["_period"], aggs, type_map)
        result_df = result_df.rename(columns={"_period": "period"}).sort_values(by="period", ascending=True, kind="mergesort")
        cols_used.append(date_col)
        cols_used.extend([c for c in used if c != "_period"])

        primary_metric = [c for c in result_df.columns if c != "period"][0]
        if len(result_df) > row_cap:
            warnings.append(f"Time series limited to {row_cap} periods.")
            result_df = result_df.tail(row_cap)

        kpis = [
            KPIItem(label="Periods", value=int(len(result_df)), formatted_value=str(len(result_df))),
        ]
        if pd.api.types.is_numeric_dtype(result_df[primary_metric]):
            valid = result_df[primary_metric].dropna()
            if not valid.empty:
                total_v = to_json_scalar(valid.sum())
                peak_idx = valid.idxmax()
                peak_period = str(result_df.loc[peak_idx, "period"])
                kpis.append(KPIItem(label=f"Total {primary_metric.replace('_', ' ').title()}", value=total_v, formatted_value=_format_number(total_v)))
                kpis.append(KPIItem(label="Peak Period", value=peak_period, formatted_value=peak_period))

        return OperationOutput(
            result_df=result_df,
            kpis=kpis,
            metrics={"interval": interval, "period_count": int(len(result_df)), "primary_metric": primary_metric},
            columns_used=list(dict.fromkeys(cols_used)),
            warnings=warnings,
            suggested_chart_type="line",
            suggested_x="period",
            suggested_y=primary_metric,
            suggested_title=f"{primary_metric.replace('_', ' ').title()} by {interval.title()}",
            rows_analyzed=rows_analyzed,
            rows_after_filter=rows_after_filter,
        )

    if op == "correlation":
        target_cols = plan.target_columns or [c for c, t in type_map.items() if t == "numeric"][:8]
        if len(target_cols) < 2:
            raise PlanExecutionError(
                "Correlation requires at least two numeric columns.",
                code="invalid_column_type",
            )
        num_df = pd.DataFrame()
        for col in target_cols:
            num_df[col] = _require_numeric(filtered_df, col, type_map)
            cols_used.append(col)
        valid_pairs = num_df.dropna()
        if len(valid_pairs) < 2:
            raise PlanExecutionError(
                "Not enough valid numeric rows to compute correlation.",
                code="insufficient_data",
            )
        corr_matrix = num_df.corr(method="pearson", min_periods=2)
        pair_rows: list[dict[str, Any]] = []
        col_list = list(num_df.columns)
        for i in range(len(col_list)):
            for j in range(i + 1, len(col_list)):
                c1, c2 = col_list[i], col_list[j]
                r_val = corr_matrix.loc[c1, c2]
                overlap = int(num_df[[c1, c2]].dropna().shape[0])
                safe_r = to_json_scalar(r_val) if pd.notna(r_val) else None
                strength = "undefined"
                if isinstance(safe_r, (int, float)):
                    mag = abs(safe_r)
                    if mag >= 0.7:
                        strength = "strong"
                    elif mag >= 0.4:
                        strength = "moderate"
                    elif mag >= 0.2:
                        strength = "weak"
                    else:
                        strength = "very weak"
                pair_rows.append(
                    {
                        "column_x": c1,
                        "column_y": c2,
                        "pearson_r": safe_r,
                        "strength": strength,
                        "paired_rows": overlap,
                    }
                )
        result_df = pd.DataFrame(pair_rows)
        if not result_df.empty and result_df["pearson_r"].notna().any():
            result_df["_abs"] = result_df["pearson_r"].abs()
            result_df = result_df.sort_values(by="_abs", ascending=False, na_position="last").drop(columns=["_abs"])

        kpis = []
        if not result_df.empty and result_df.iloc[0]["pearson_r"] is not None:
            top = result_df.iloc[0]
            kpis.append(
                KPIItem(
                    label=f"Pearson r ({top['column_x']} vs {top['column_y']})",
                    value=to_json_scalar(top["pearson_r"]),
                    formatted_value=f"{float(top['pearson_r']):.3f}",
                )
            )
            kpis.append(KPIItem(label="Relationship Strength", value=str(top["strength"]), formatted_value=str(top["strength"]).title()))

        warnings.append("Correlation measures linear association, not causation.")
        suggested_chart: ChartType = "scatter" if len(col_list) == 2 else "bar"
        return OperationOutput(
            result_df=result_df.head(row_cap),
            kpis=kpis,
            metrics={"pairs": pair_rows[:25], "pair_columns": col_list[:2]},
            columns_used=list(dict.fromkeys(cols_used)),
            warnings=warnings,
            suggested_chart_type=suggested_chart,
            suggested_x=col_list[0] if len(col_list) == 2 else "column_x",
            suggested_y=col_list[1] if len(col_list) == 2 else "pearson_r",
            suggested_title=(
                f"{col_list[0].replace('_', ' ').title()} vs {col_list[1].replace('_', ' ').title()}"
                if len(col_list) == 2
                else "Pairwise Pearson Correlations"
            ),
            rows_analyzed=rows_analyzed,
            rows_after_filter=rows_after_filter,
        )

    if op == "missing_values":
        cols = plan.target_columns or list(df.columns)
        cols_used.extend(cols)
        rows = []
        denom = max(1, len(filtered_df))
        for col in cols:
            s = filtered_df[col]
            missing = int(s.isna().sum())
            rows.append(
                {
                    "column": col,
                    "inferred_type": type_map.get(col, "text"),
                    "missing_count": missing,
                    "non_null_count": int(len(filtered_df) - missing),
                    "missing_pct": round((missing / denom) * 100.0, 2) if len(filtered_df) else 0.0,
                }
            )
        result_df = pd.DataFrame(rows).sort_values(by="missing_count", ascending=False, kind="mergesort")
        total_missing = int(result_df["missing_count"].sum())
        cols_with_missing = int((result_df["missing_count"] > 0).sum())
        kpis = [
            KPIItem(label="Total Missing Cells", value=total_missing, formatted_value=_format_number(total_missing)),
            KPIItem(label="Columns With Missing", value=cols_with_missing, formatted_value=str(cols_with_missing)),
        ]
        return OperationOutput(
            result_df=result_df.head(row_cap),
            kpis=kpis,
            metrics={"total_missing_cells": total_missing, "columns_with_missing": cols_with_missing},
            columns_used=list(dict.fromkeys(cols_used)),
            warnings=warnings,
            suggested_chart_type="bar" if total_missing > 0 else "none",
            suggested_x="column",
            suggested_y="missing_count",
            suggested_title="Missing Values by Column",
            rows_analyzed=rows_analyzed,
            rows_after_filter=rows_after_filter,
        )

    if op == "distribution":
        target = plan.target_columns[0] if plan.target_columns else (
            next((c for c, t in type_map.items() if t == "numeric"), None)
        )
        if not target:
            raise PlanExecutionError("distribution requires a numeric column.", code="invalid_column_type")
        cols_used.append(target)
        num_s = _require_numeric(filtered_df, target, type_map).dropna()
        if num_s.empty:
            raise PlanExecutionError(f"Column '{target}' has no valid numeric values.", code="insufficient_data")
        bins = plan.chart.bins or min(20, max(5, int(math.sqrt(len(num_s)))))
        counts, edges = np.histogram(num_s.to_numpy(dtype=float), bins=bins)
        bin_rows = []
        for idx, cnt in enumerate(counts):
            left = round(float(edges[idx]), 2)
            right = round(float(edges[idx + 1]), 2)
            bin_rows.append({"bin_label": f"{left:g} – {right:g}", "bin_start": left, "bin_end": right, "count": int(cnt)})
        result_df = pd.DataFrame(bin_rows)
        kpis = [
            KPIItem(label="Mean", value=to_json_scalar(num_s.mean()), formatted_value=_format_number(to_json_scalar(num_s.mean()))),
            KPIItem(label="Median", value=to_json_scalar(num_s.median()), formatted_value=_format_number(to_json_scalar(num_s.median()))),
            KPIItem(label="Min", value=to_json_scalar(num_s.min()), formatted_value=_format_number(to_json_scalar(num_s.min()))),
            KPIItem(label="Max", value=to_json_scalar(num_s.max()), formatted_value=_format_number(to_json_scalar(num_s.max()))),
        ]
        return OperationOutput(
            result_df=result_df,
            kpis=kpis,
            metrics={"column": target, "bins": bins, "raw_sample_count": int(len(num_s))},
            columns_used=list(dict.fromkeys(cols_used)),
            warnings=warnings,
            suggested_chart_type="histogram",
            suggested_x="bin_label",
            suggested_y="count",
            suggested_title=f"Distribution of {target.replace('_', ' ').title()}",
            rows_analyzed=rows_analyzed,
            rows_after_filter=rows_after_filter,
        )

    if op == "anomaly_detection":
        target = plan.target_columns[0] if plan.target_columns else (
            plan.aggregations[0].column if plan.aggregations and plan.aggregations[0].column else (
                next((c for c, t in type_map.items() if t == "numeric"), None)
            )
        )
        if not target:
            raise PlanExecutionError("anomaly_detection requires a numeric column.", code="invalid_column_type")
        cols_used.append(target)

        # If a date column & interval are specified, detect unusual changes on aggregated periods.
        if plan.date_column:
            cols_used.append(plan.date_column)
            dt_s = _require_datetime(filtered_df, plan.date_column, type_map)
            interval = plan.date_interval or "month"
            temp = filtered_df.copy()
            temp["_period"] = _bucket_datetime(dt_s, interval)
            temp[target] = _require_numeric(temp, target, type_map)
            temp = temp.loc[temp["_period"].notna() & temp[target].notna()]
            series_df = (
                temp.groupby("_period", observed=True)[target]
                .sum()
                .reset_index()
                .rename(columns={"_period": "label", target: "value"})
                .sort_values("label")
            )
            source_df = series_df
            value_col = "value"
            label_col = "label"
        else:
            num_s = _require_numeric(filtered_df, target, type_map)
            temp = filtered_df.copy()
            temp["_value"] = num_s
            temp = temp.loc[temp["_value"].notna()].copy()
            temp["_row_id"] = temp.index.map(lambda i: f"row_{int(i) + 1}")
            source_df = temp
            value_col = "_value"
            label_col = "_row_id"

        values = pd.to_numeric(source_df[value_col], errors="coerce").dropna()
        if len(values) < 4:
            warnings.append("Fewer than 4 numeric observations available; anomaly bounds may be unreliable.")
            return OperationOutput(
                result_df=pd.DataFrame(columns=["label", "value", "reason"]),
                kpis=[KPIItem(label="Anomalies Found", value=0, formatted_value="0")],
                metrics={"anomaly_count": 0, "method": plan.anomaly_method},
                columns_used=list(dict.fromkeys(cols_used)),
                warnings=warnings,
                rows_analyzed=rows_analyzed,
                rows_after_filter=rows_after_filter,
            )

        if plan.anomaly_method == "zscore":
            mean_v = float(values.mean())
            std_v = float(values.std())
            if std_v == 0.0:
                mask = pd.Series(False, index=source_df.index)
                lower, upper = mean_v, mean_v
            else:
                z = (source_df[value_col] - mean_v).abs() / std_v
                mask = z > plan.anomaly_threshold
                lower = mean_v - plan.anomaly_threshold * std_v
                upper = mean_v + plan.anomaly_threshold * std_v
        else:
            q1 = float(values.quantile(0.25))
            q3 = float(values.quantile(0.75))
            iqr = q3 - q1
            lower = q1 - plan.anomaly_threshold * iqr
            upper = q3 + plan.anomaly_threshold * iqr
            mask = (source_df[value_col] < lower) | (source_df[value_col] > upper)

        anomalies = source_df.loc[mask].copy()
        out_rows = []
        for _, row in anomalies.head(row_cap).iterrows():
            val = float(row[value_col])
            out_rows.append(
                {
                    "label": str(row[label_col]),
                    "value": round(val, 4),
                    "direction": "high" if val > upper else "low",
                    "lower_bound": round(lower, 4),
                    "upper_bound": round(upper, 4),
                }
            )
        result_df = pd.DataFrame(out_rows, columns=["label", "value", "direction", "lower_bound", "upper_bound"])
        kpis = [
            KPIItem(label="Anomalies Found", value=int(len(anomalies)), formatted_value=str(len(anomalies))),
            KPIItem(label="Normal Lower Bound", value=round(lower, 2), formatted_value=_format_number(round(lower, 2))),
            KPIItem(label="Normal Upper Bound", value=round(upper, 2), formatted_value=_format_number(round(upper, 2))),
        ]
        return OperationOutput(
            result_df=result_df,
            kpis=kpis,
            metrics={
                "anomaly_count": int(len(anomalies)),
                "method": plan.anomaly_method,
                "threshold": plan.anomaly_threshold,
                "lower_bound": round(lower, 4),
                "upper_bound": round(upper, 4),
            },
            columns_used=list(dict.fromkeys(cols_used)),
            warnings=warnings,
            suggested_chart_type="bar" if not result_df.empty else "none",
            suggested_x="label",
            suggested_y="value",
            suggested_title=f"Detected Anomalies in {target.replace('_', ' ').title()}",
            rows_analyzed=rows_analyzed,
            rows_after_filter=rows_after_filter,
        )

    if op == "distinct_counts":
        target = plan.target_columns[0] if plan.target_columns else (
            plan.group_by[0] if plan.group_by else (
                next((c for c, t in type_map.items() if t == "categorical"), None)
            )
        )
        if not target:
            raise PlanExecutionError("distinct_counts requires a target column.", code="invalid_plan")
        cols_used.append(target)
        vc = filtered_df[target].fillna("(missing)").astype(str).value_counts(dropna=False)
        total = max(1, int(vc.sum()))
        result_df = pd.DataFrame(
            {
                target: vc.index.tolist(),
                "count": [int(v) for v in vc.values],
                "share_pct": [round((int(v) / total) * 100.0, 2) for v in vc.values],
            }
        ).head(row_cap)
        kpis = [
            KPIItem(label="Distinct Values", value=int(len(vc)), formatted_value=_format_number(len(vc))),
        ]
        if not result_df.empty:
            kpis.append(KPIItem(label="Most Common", value=str(result_df.iloc[0][target]), formatted_value=str(result_df.iloc[0][target])))
        return OperationOutput(
            result_df=result_df,
            kpis=kpis,
            metrics={"distinct_count": int(len(vc))},
            columns_used=list(dict.fromkeys(cols_used)),
            warnings=warnings,
            suggested_chart_type="bar",
            suggested_x=target,
            suggested_y="count",
            suggested_title=f"Value Counts for {target.replace('_', ' ').title()}",
            rows_analyzed=rows_analyzed,
            rows_after_filter=rows_after_filter,
        )

    raise PlanExecutionError(f"Unsupported operation '{op}'.", code="unsupported_operation")
