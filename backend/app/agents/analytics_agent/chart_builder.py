"""Deterministic Plotly-compatible chart specification builder.

All chart data points come strictly from computed pandas DataFrames — never
from LLM-generated values or arbitrary JavaScript/HTML strings.
"""

from __future__ import annotations

import math

import pandas as pd

from app.agents.analytics_agent.profiling import to_json_scalar
from app.agents.analytics_agent.schemas import (
    AnalysisPlan,
    ChartSpec,
    ChartType,
    PlotlyTrace,
    ScalarValue,
)

_MAX_PIE_SLICES = 12


def _safe_float_list(series: pd.Series) -> list[float | None]:
    out: list[float | None] = []
    for item in series:
        try:
            fval = float(item)
            out.append(round(fval, 4) if math.isfinite(fval) else None)
        except (TypeError, ValueError):
            out.append(None)
    return out


def _pick_columns(
    result_df: pd.DataFrame,
    plan: AnalysisPlan,
    suggested_x: str | None,
    suggested_y: str | None,
) -> tuple[str | None, str | None]:
    cols = list(result_df.columns)
    if not cols:
        return None, None
    x_col = plan.chart.x_column if plan.chart.x_column in cols else (suggested_x if suggested_x in cols else None)
    y_col = plan.chart.y_column if plan.chart.y_column in cols else (suggested_y if suggested_y in cols else None)

    if x_col is None:
        x_col = cols[0]
    if y_col is None:
        numeric_candidates = [
            c for c in cols if c != x_col and pd.api.types.is_numeric_dtype(result_df[c])
        ]
        y_col = numeric_candidates[0] if numeric_candidates else None
    return x_col, y_col


def _build_layout(title: str, x_label: str | None, y_label: str | None, chart_type: str) -> dict:
    layout: dict = {
        "title": {"text": title},
        "hovermode": "closest",
        "margin": {"l": 56, "r": 24, "t": 44, "b": 56},
    }
    if chart_type != "pie":
        layout["xaxis"] = {"title": {"text": x_label or ""}}
        layout["yaxis"] = {"title": {"text": y_label or ""}}
    if chart_type == "bar":
        layout["barmode"] = "group"
    return layout


def build_chart_spec(
    result_df: pd.DataFrame,
    plan: AnalysisPlan,
    *,
    raw_df: pd.DataFrame | None = None,
    suggested_chart_type: ChartType = "none",
    suggested_x: str | None = None,
    suggested_y: str | None = None,
    suggested_title: str | None = None,
    max_points: int = 200,
) -> tuple[ChartSpec | None, list[str]]:
    """Build a strictly typed Plotly-compatible ``ChartSpec`` from real results."""
    warnings: list[str] = []
    requested = plan.chart.chart_type if plan.chart.chart_type != "none" else suggested_chart_type
    if requested == "none":
        return None, warnings

    # Scatter plot uses raw paired numeric columns when computing correlation.
    if requested == "scatter" and raw_df is not None and not raw_df.empty:
        sx = plan.chart.x_column if plan.chart.x_column in raw_df.columns else (
            plan.target_columns[0] if len(plan.target_columns) >= 2 and plan.target_columns[0] in raw_df.columns else suggested_x
        )
        sy = plan.chart.y_column if plan.chart.y_column in raw_df.columns else (
            plan.target_columns[1] if len(plan.target_columns) >= 2 and plan.target_columns[1] in raw_df.columns else suggested_y
        )
        if sx and sy and sx in raw_df.columns and sy in raw_df.columns:
            paired = pd.DataFrame(
                {
                    "x": pd.to_numeric(raw_df[sx], errors="coerce"),
                    "y": pd.to_numeric(raw_df[sy], errors="coerce"),
                }
            ).dropna()
            if not paired.empty:
                truncated = len(paired) > max_points
                if truncated:
                    paired = paired.iloc[:: max(1, len(paired) // max_points)].head(max_points)
                    warnings.append(f"Scatter plot downsampled to {len(paired)} points for responsiveness.")
                title = plan.chart.title or suggested_title or f"{sy} vs {sx}"
                return (
                    ChartSpec(
                        chart_type="scatter",
                        title=title,
                        x_label=sx,
                        y_label=sy,
                        point_count=int(len(paired)),
                        truncated=truncated,
                        traces=[
                            PlotlyTrace(
                                type="scatter",
                                mode="markers",
                                name=f"{sy} vs {sx}",
                                x=[to_json_scalar(v) for v in paired["x"].tolist()],
                                y=_safe_float_list(paired["y"]),
                            )
                        ],
                        layout=_build_layout(title, sx, sy, "scatter"),
                    ),
                    warnings,
                )

    if result_df.empty:
        return None, warnings

    x_col, y_col = _pick_columns(result_df, plan, suggested_x, suggested_y)
    if not x_col or not y_col:
        return None, warnings

    y_numeric = pd.to_numeric(result_df[y_col], errors="coerce")
    if y_numeric.dropna().empty:
        return None, warnings

    working = result_df.copy()
    working["_y_num"] = y_numeric
    working = working.loc[working["_y_num"].notna()]
    if working.empty:
        return None, warnings

    truncated = False
    if len(working) > max_points:
        working = working.head(max_points)
        truncated = True
        warnings.append(f"Chart limited to {max_points} data points.")

    x_vals: list[ScalarValue] = [to_json_scalar(v) for v in working[x_col].tolist()]
    y_vals = _safe_float_list(working["_y_num"])
    title = plan.chart.title or suggested_title or f"{y_col.replace('_', ' ').title()} by {x_col.replace('_', ' ').title()}"

    if requested == "pie":
        if (working["_y_num"] < 0).any():
            warnings.append("Negative values cannot be shown in a pie chart; switched to a bar chart.")
            requested = "bar"
        elif len(working) > _MAX_PIE_SLICES:
            top = working.sort_values("_y_num", ascending=False).head(_MAX_PIE_SLICES - 1)
            other_sum = float(working.drop(top.index)["_y_num"].sum())
            labels = [str(to_json_scalar(v)) for v in top[x_col].tolist()]
            values = [round(float(v), 4) for v in top["_y_num"].tolist()]
            if other_sum > 0:
                labels.append("Other")
                values.append(round(other_sum, 4))
            warnings.append(f"Pie chart grouped tail categories into 'Other' (top {_MAX_PIE_SLICES - 1} shown).")
            return (
                ChartSpec(
                    chart_type="pie",
                    title=title,
                    x_label=x_col,
                    y_label=y_col,
                    point_count=len(values),
                    truncated=True,
                    traces=[PlotlyTrace(type="pie", name=y_col, labels=labels, values=values)],
                    layout=_build_layout(title, None, None, "pie"),
                ),
                warnings,
            )
        else:
            labels = [str(v) for v in x_vals]
            values = [float(v) for v in y_vals if v is not None]
            return (
                ChartSpec(
                    chart_type="pie",
                    title=title,
                    x_label=x_col,
                    y_label=y_col,
                    point_count=len(values),
                    truncated=truncated,
                    traces=[PlotlyTrace(type="pie", name=y_col, labels=labels, values=values)],
                    layout=_build_layout(title, None, None, "pie"),
                ),
                warnings,
            )

    if requested == "line":
        return (
            ChartSpec(
                chart_type="line",
                title=title,
                x_label=x_col,
                y_label=y_col,
                point_count=len(x_vals),
                truncated=truncated,
                traces=[
                    PlotlyTrace(
                        type="scatter",
                        mode="lines+markers",
                        name=y_col.replace("_", " ").title(),
                        x=x_vals,
                        y=y_vals,
                    )
                ],
                layout=_build_layout(title, x_col, y_col, "line"),
            ),
            warnings,
        )

    if requested == "histogram":
        return (
            ChartSpec(
                chart_type="histogram",
                title=title,
                x_label=x_col,
                y_label=y_col,
                point_count=len(x_vals),
                truncated=truncated,
                traces=[
                    PlotlyTrace(
                        type="bar",
                        name="Frequency",
                        x=x_vals,
                        y=y_vals,
                    )
                ],
                layout=_build_layout(title, x_col, y_col, "histogram"),
            ),
            warnings,
        )

    if requested == "scatter":
        return (
            ChartSpec(
                chart_type="scatter",
                title=title,
                x_label=x_col,
                y_label=y_col,
                point_count=len(x_vals),
                truncated=truncated,
                traces=[
                    PlotlyTrace(
                        type="scatter",
                        mode="markers",
                        name=y_col.replace("_", " ").title(),
                        x=x_vals,
                        y=y_vals,
                    )
                ],
                layout=_build_layout(title, x_col, y_col, "scatter"),
            ),
            warnings,
        )

    # Default: bar chart
    return (
        ChartSpec(
            chart_type="bar",
            title=title,
            x_label=x_col,
            y_label=y_col,
            point_count=len(x_vals),
            truncated=truncated,
            traces=[
                PlotlyTrace(
                    type="bar",
                    name=y_col.replace("_", " ").title(),
                    x=x_vals,
                    y=y_vals,
                )
            ],
            layout=_build_layout(title, x_col, y_col, "bar"),
        ),
        warnings,
    )
