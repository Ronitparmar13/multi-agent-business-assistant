"""Deterministic type inference, dataset profiling, and bounded previews."""

from __future__ import annotations

import math
import re
from datetime import date, datetime
from typing import Any

import numpy as np
import pandas as pd

from app.agents.analytics_agent.schemas import (
    CategoryCount,
    ColumnProfile,
    DatasetPreview,
    DatasetProfile,
    DatetimeStats,
    InferredColumnType,
    NumericStats,
    ScalarValue,
)
from app.tools.analytics.validation import sanitize_untrusted_text

_NUMERIC_CLEAN_RE = re.compile(r"^[\s$€£₹+-]*([0-9][0-9,]*\.?[0-9]*|\.[0-9]+)(%?)\s*$")
_PURE_NUMBER_RE = re.compile(r"^[+-]?\d+(\.\d+)?$")
_BOOL_TRUE = frozenset({"true", "yes", "y", "1"})
_BOOL_FALSE = frozenset({"false", "no", "n", "0"})
_BOOL_STRICT_TRUE = frozenset({"true", "false", "yes", "no"})
_DATE_HINT_RE = re.compile(r"(\d{4}[-/]\d{1,2}[-/]\d{1,2})|(\d{1,2}[-/]\d{1,2}[-/]\d{2,4})|([A-Za-z]{3,9}\s+\d{1,2},?\s+\d{4})")
_INFER_THRESHOLD = 0.85
_MAX_CATEGORICAL_DISTINCT = 50
_MAX_CATEGORICAL_RATIO = 0.5


def to_json_scalar(value: Any) -> ScalarValue:
    """Convert a pandas/numpy cell value into a strict finite JSON scalar."""
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, np.bool_):
        return bool(value)
    if isinstance(value, (pd.Timestamp, datetime)):
        if pd.isna(value):
            return None
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, (int, np.integer)):
        return int(value)
    if isinstance(value, (float, np.floating)):
        fval = float(value)
        if not math.isfinite(fval):
            return None
        return round(fval, 6)
    try:
        if pd.isna(value):
            return None
    except (TypeError, ValueError):
        pass
    return str(value)


def _round_finite(value: Any) -> float | None:
    if value is None:
        return None
    try:
        fval = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(fval):
        return None
    return round(fval, 4)


def try_coerce_numeric(series: pd.Series) -> tuple[pd.Series | None, float]:
    """Coerce numeric or currency/comma/percent string series safely.

    Returns ``(numeric_series, success_ratio)``. Returns ``(None, 0.0)`` when
    the series does not meet the confidence threshold.
    """
    if pd.api.types.is_bool_dtype(series):
        return None, 0.0
    if pd.api.types.is_numeric_dtype(series):
        coerced = pd.to_numeric(series, errors="coerce")
        return coerced, 1.0

    non_null = series.dropna()
    if non_null.empty:
        return None, 0.0

    # Fast check against string representations on a bounded sample first.
    sample = non_null.head(200)
    matches = 0
    for item in sample:
        if isinstance(item, (int, float, np.number)) and not isinstance(item, (bool, np.bool_)):
            matches += 1
        elif isinstance(item, str) and _NUMERIC_CLEAN_RE.fullmatch(item):
            matches += 1
    if (matches / len(sample)) < _INFER_THRESHOLD:
        return None, 0.0

    def _clean_num(val: Any) -> float:
        if val is None or (isinstance(val, float) and math.isnan(val)):
            return math.nan
        if isinstance(val, (bool, np.bool_)):
            return math.nan
        if isinstance(val, (int, float, np.number)):
            return float(val)
        text = str(val).strip()
        if not text:
            return math.nan
        # Preserve negative sign and strip currency symbols, commas, trailing %.
        sign = -1.0 if text.startswith("-") else 1.0
        stripped = text.lstrip("+- \t").replace(",", "")
        for sym in ("$", "€", "£", "₹"):
            stripped = stripped.replace(sym, "")
        stripped = stripped.strip()
        if stripped.endswith("%"):
            stripped = stripped[:-1].strip()
        try:
            num = float(stripped)
            return sign * num if math.isfinite(num) else math.nan
        except ValueError:
            return math.nan

    coerced = series.map(_clean_num).astype("float64")
    parsed_count = int(coerced.notna().sum())
    ratio = parsed_count / len(non_null)
    if ratio >= _INFER_THRESHOLD:
        return coerced, ratio
    return None, ratio


def try_coerce_datetime(series: pd.Series) -> tuple[pd.Series | None, float]:
    """Conservatively detect and parse datetime columns without mangling numbers."""
    if pd.api.types.is_datetime64_any_dtype(series):
        return pd.to_datetime(series, errors="coerce"), 1.0
    if pd.api.types.is_numeric_dtype(series) or pd.api.types.is_bool_dtype(series):
        return None, 0.0

    non_null = series.dropna()
    if non_null.empty:
        return None, 0.0

    sample = non_null.head(200)
    date_like = 0
    for item in sample:
        if isinstance(item, (pd.Timestamp, datetime, date)):
            date_like += 1
        elif isinstance(item, str):
            text = item.strip()
            if _PURE_NUMBER_RE.fullmatch(text):
                continue
            if _DATE_HINT_RE.search(text):
                date_like += 1
    if (date_like / len(sample)) < _INFER_THRESHOLD:
        return None, 0.0

    coerced = pd.to_datetime(series, errors="coerce", format="mixed")
    parsed_count = int(coerced.notna().sum())
    ratio = parsed_count / len(non_null)
    if ratio >= _INFER_THRESHOLD:
        return coerced, ratio
    return None, ratio


def _is_boolean_series(series: pd.Series) -> bool:
    if pd.api.types.is_bool_dtype(series):
        return True
    non_null = series.dropna()
    if non_null.empty:
        return False
    lowered = {str(item).strip().lower() for item in non_null.head(500)}
    if not lowered:
        return False
    if lowered.issubset(_BOOL_STRICT_TRUE):
        return True
    return False


def infer_column_type(
    series: pd.Series,
) -> tuple[InferredColumnType, pd.Series | None, pd.Series | None]:
    """Infer semantic column type and return optional coerced numeric/datetime series."""
    non_null = series.dropna()
    if non_null.empty:
        return "empty", None, None

    if _is_boolean_series(series):
        return "boolean", None, None

    if pd.api.types.is_datetime64_any_dtype(series):
        return "datetime", None, pd.to_datetime(series, errors="coerce")

    num_series, _ = try_coerce_numeric(series)
    if num_series is not None:
        return "numeric", num_series, None

    dt_series, _ = try_coerce_datetime(series)
    if dt_series is not None:
        return "datetime", None, dt_series

    distinct = int(non_null.astype(str).nunique())
    total = len(non_null)
    if distinct <= _MAX_CATEGORICAL_DISTINCT and (total <= 20 or (distinct / total) <= _MAX_CATEGORICAL_RATIO):
        return "categorical", None, None
    return "text", None, None


def prepare_dataframe_for_analytics(df: pd.DataFrame) -> tuple[pd.DataFrame, dict[str, InferredColumnType]]:
    """Return a copy with detected numeric and datetime columns coerced consistently."""
    working = df.copy()
    type_map: dict[str, InferredColumnType] = {}
    for col in working.columns:
        inferred, num_s, dt_s = infer_column_type(working[col])
        type_map[col] = inferred
        if inferred == "numeric" and num_s is not None:
            working[col] = num_s
        elif inferred == "datetime" and dt_s is not None:
            working[col] = dt_s
    return working, type_map


def _safe_sample_values(series: pd.Series, max_samples: int = 3) -> list[str]:
    samples: list[str] = []
    seen: set[str] = set()
    for item in series.dropna():
        text = sanitize_untrusted_text(to_json_scalar(item), max_len=48)
        if text and text not in seen:
            seen.add(text)
            samples.append(text)
        if len(samples) >= max_samples:
            break
    return samples


def profile_dataframe(
    df: pd.DataFrame,
    *,
    original_column_map: dict[str, str] | None = None,
    sheet_name: str | None = None,
    available_sheets: list[str] | None = None,
    warnings: list[str] | None = None,
) -> DatasetProfile:
    """Compute a complete deterministic profile for a normalized DataFrame."""
    row_count = int(len(df))
    col_count = int(len(df.columns))
    total_cells = row_count * col_count
    missing_cells = int(df.isna().sum().sum()) if total_cells else 0
    missing_pct = round((missing_cells / total_cells) * 100.0, 2) if total_cells else 0.0
    duplicate_rows = int(df.duplicated().sum()) if row_count else 0

    col_profiles: list[ColumnProfile] = []
    numeric_cols: list[str] = []
    datetime_cols: list[str] = []
    boolean_cols: list[str] = []
    categorical_cols: list[str] = []
    text_cols: list[str] = []
    empty_cols: list[str] = []
    profile_warnings = list(warnings or [])

    orig_map = original_column_map or {}
    for col in df.columns:
        series = df[col]
        inferred, num_s, dt_s = infer_column_type(series)
        null_count = int(series.isna().sum())
        non_null_count = row_count - null_count
        null_pct = round((null_count / row_count) * 100.0, 2) if row_count else 0.0
        distinct_count = int(series.dropna().nunique()) if non_null_count else 0

        numeric_stats: NumericStats | None = None
        datetime_stats: DatetimeStats | None = None
        top_values: list[CategoryCount] = []

        if inferred == "numeric" and num_s is not None:
            numeric_cols.append(col)
            valid = num_s.dropna()
            if not valid.empty:
                numeric_stats = NumericStats(
                    min=_round_finite(valid.min()),
                    max=_round_finite(valid.max()),
                    mean=_round_finite(valid.mean()),
                    median=_round_finite(valid.median()),
                    std=_round_finite(valid.std()) if len(valid) > 1 else 0.0,
                    q25=_round_finite(valid.quantile(0.25)),
                    q75=_round_finite(valid.quantile(0.75)),
                    sum=_round_finite(valid.sum()),
                )
        elif inferred == "datetime" and dt_s is not None:
            datetime_cols.append(col)
            valid_dt = dt_s.dropna()
            if not valid_dt.empty:
                min_dt = valid_dt.min()
                max_dt = valid_dt.max()
                datetime_stats = DatetimeStats(
                    min_date=min_dt.date().isoformat() if pd.notna(min_dt) else None,
                    max_date=max_dt.date().isoformat() if pd.notna(max_dt) else None,
                    span_days=int((max_dt - min_dt).days) if pd.notna(min_dt) and pd.notna(max_dt) else None,
                )
        elif inferred == "boolean":
            boolean_cols.append(col)
        elif inferred == "categorical":
            categorical_cols.append(col)
        elif inferred == "empty":
            empty_cols.append(col)
            profile_warnings.append(f"Column '{col}' contains only empty values.")
        else:
            text_cols.append(col)

        if inferred in {"categorical", "boolean"} and non_null_count:
            vc = series.dropna().astype(str).value_counts().head(10)
            top_values = [
                CategoryCount(value=sanitize_untrusted_text(idx, max_len=64), count=int(cnt))
                for idx, cnt in vc.items()
            ]

        if non_null_count and null_pct >= 50.0:
            profile_warnings.append(
                f"Column '{col}' has {null_pct:.1f}% missing values."
            )

        col_profiles.append(
            ColumnProfile(
                name=col,
                original_name=orig_map.get(col, col),
                inferred_type=inferred,
                raw_dtype=str(series.dtype),
                non_null_count=non_null_count,
                null_count=null_count,
                null_pct=null_pct,
                distinct_count=distinct_count,
                sample_values=_safe_sample_values(series),
                numeric_stats=numeric_stats,
                datetime_stats=datetime_stats,
                top_values=top_values,
            )
        )

    if duplicate_rows > 0:
        profile_warnings.append(
            f"Dataset contains {duplicate_rows} exact duplicate row(s)."
        )

    return DatasetProfile(
        row_count=row_count,
        column_count=col_count,
        duplicate_row_count=duplicate_rows,
        missing_cell_count=missing_cells,
        missing_cell_pct=missing_pct,
        total_cell_count=total_cells,
        numeric_columns=numeric_cols,
        datetime_columns=datetime_cols,
        boolean_columns=boolean_cols,
        categorical_columns=categorical_cols,
        text_columns=text_cols,
        empty_columns=empty_cols,
        sheet_name=sheet_name,
        available_sheets=list(available_sheets or []),
        warnings=profile_warnings[:30],
        columns=col_profiles,
    )


def build_preview(
    df: pd.DataFrame,
    *,
    offset: int = 0,
    limit: int = 25,
) -> DatasetPreview:
    """Return a bounded, JSON-safe slice of rows from a DataFrame."""
    safe_offset = max(0, int(offset))
    safe_limit = max(1, min(100, int(limit)))
    total_rows = int(len(df))
    sliced = df.iloc[safe_offset : safe_offset + safe_limit]
    columns = list(df.columns)
    rows: list[dict[str, ScalarValue]] = []
    for record in sliced.to_dict(orient="records"):
        rows.append({col: to_json_scalar(record.get(col)) for col in columns})
    return DatasetPreview(
        columns=columns,
        rows=rows,
        total_rows=total_rows,
        offset=safe_offset,
        limit=safe_limit,
    )


def build_sanitized_schema_for_llm(
    profile: DatasetProfile,
    *,
    max_columns: int = 60,
    max_samples_per_col: int = 3,
) -> dict[str, Any]:
    """Build a minimal, sanitized schema snapshot for LLM planning.

    Never sends full datasets or unbounded raw customer rows to the LLM.
    Strips potential delimiter tags from untrusted column names and samples.
    """
    cols_payload: list[dict[str, Any]] = []
    for col in profile.columns[:max_columns]:
        safe_name = sanitize_untrusted_text(col.name, max_len=80).replace("<", "").replace(">", "")
        safe_samples = [
            sanitize_untrusted_text(val, max_len=36).replace("<", "").replace(">", "")
            for val in col.sample_values[:max_samples_per_col]
        ]
        cols_payload.append(
            {
                "name": safe_name,
                "type": col.inferred_type,
                "distinct_count": col.distinct_count,
                "null_count": col.null_count,
                "examples": safe_samples,
            }
        )
    return {
        "row_count": profile.row_count,
        "column_count": profile.column_count,
        "truncated_columns": max(0, profile.column_count - max_columns),
        "numeric_columns": profile.numeric_columns[:max_columns],
        "datetime_columns": profile.datetime_columns[:max_columns],
        "categorical_columns": profile.categorical_columns[:max_columns],
        "columns": cols_payload,
    }
