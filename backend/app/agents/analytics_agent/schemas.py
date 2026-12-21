"""Strict Pydantic schemas for the Analytics Agent and Safe Code Execution."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

AnalysisOperation = Literal[
    "summary",
    "aggregate",
    "group_aggregate",
    "top_n",
    "filter_rows",
    "time_series",
    "compare",
    "correlation",
    "missing_values",
    "distribution",
    "anomaly_detection",
    "distinct_counts",
]

FilterOperator = Literal[
    "eq",
    "neq",
    "gt",
    "gte",
    "lt",
    "lte",
    "in",
    "not_in",
    "contains",
    "not_contains",
    "is_null",
    "is_not_null",
]

AggregationFunc = Literal[
    "count",
    "sum",
    "mean",
    "median",
    "min",
    "max",
    "std",
    "nunique",
]

DateInterval = Literal["day", "week", "month", "quarter", "year"]
ChartType = Literal["none", "bar", "line", "pie", "histogram", "scatter"]
SortDirection = Literal["asc", "desc"]
InferredColumnType = Literal["numeric", "datetime", "boolean", "categorical", "text", "empty"]
AnomalyMethod = Literal["iqr", "zscore"]
AnalyticsQueryStatus = Literal[
    "success",
    "clarification_needed",
    "unsupported",
    "rejected_unsafe",
    "failed",
]

ScalarValue = str | int | float | bool | None

MAX_FILTER_VALUE_LEN = 200
MAX_IN_VALUES = 50
MAX_FILTERS = 10
MAX_GROUP_BY = 3
MAX_AGGREGATIONS = 8
MAX_TARGET_COLUMNS = 10
MAX_LIMIT_ROWS = 500


class FilterClause(BaseModel):
    """One validated, allowlisted row filter predicate."""

    model_config = ConfigDict(extra="forbid")

    column: str = Field(..., min_length=1, max_length=120)
    op: FilterOperator
    value: ScalarValue | list[ScalarValue] = None

    @field_validator("column")
    @classmethod
    def strip_column(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("filter column must not be blank")
        return cleaned

    @model_validator(mode="after")
    def validate_value_for_operator(self) -> "FilterClause":
        if self.op in {"is_null", "is_not_null"}:
            self.value = None
            return self
        if self.op in {"in", "not_in"}:
            if not isinstance(self.value, list) or not self.value:
                raise ValueError(f"filter operator '{self.op}' requires a non-empty list")
            if len(self.value) > MAX_IN_VALUES:
                raise ValueError(f"filter list exceeds maximum of {MAX_IN_VALUES} values")
            for item in self.value:
                if isinstance(item, str) and len(item) > MAX_FILTER_VALUE_LEN:
                    raise ValueError("filter string value exceeds maximum length")
            return self
        if isinstance(self.value, list):
            raise ValueError(f"filter operator '{self.op}' requires a scalar value")
        if self.value is None:
            raise ValueError(f"filter operator '{self.op}' requires a non-null value")
        if isinstance(self.value, str) and len(self.value) > MAX_FILTER_VALUE_LEN:
            raise ValueError("filter string value exceeds maximum length")
        if self.op in {"contains", "not_contains"} and not isinstance(self.value, str):
            raise ValueError(f"filter operator '{self.op}' requires a string value")
        return self


class AggregationSpec(BaseModel):
    """One allowlisted aggregation function applied to an optional column."""

    model_config = ConfigDict(extra="forbid")

    func: AggregationFunc
    column: str | None = Field(default=None, max_length=120)
    alias: str | None = Field(default=None, max_length=80)

    @field_validator("column", "alias")
    @classmethod
    def strip_optional(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None

    @model_validator(mode="after")
    def column_required_except_count(self) -> "AggregationSpec":
        if self.func != "count" and not self.column:
            raise ValueError(f"aggregation '{self.func}' requires a column name")
        return self


class SortSpec(BaseModel):
    """Sort instruction over computed result columns."""

    model_config = ConfigDict(extra="forbid")

    column: str = Field(..., min_length=1, max_length=120)
    direction: SortDirection = "desc"

    @field_validator("column")
    @classmethod
    def strip_column(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("sort column must not be blank")
        return cleaned


class ChartConfig(BaseModel):
    """Validated chart configuration derived from computed result columns."""

    model_config = ConfigDict(extra="forbid")

    chart_type: ChartType = "none"
    title: str | None = Field(default=None, max_length=160)
    x_column: str | None = Field(default=None, max_length=120)
    y_column: str | None = Field(default=None, max_length=120)
    series_column: str | None = Field(default=None, max_length=120)
    bins: int | None = Field(default=None, ge=5, le=50)

    @field_validator("title", "x_column", "y_column", "series_column")
    @classmethod
    def strip_opt(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None


class AnalysisPlan(BaseModel):
    """Structured, non-executable analytical plan produced by the LLM planner."""

    model_config = ConfigDict(extra="forbid")

    intent_status: Literal["ready", "clarification_needed", "unsupported", "rejected_unsafe"] = "ready"
    operation: AnalysisOperation | None = None
    filters: list[FilterClause] = Field(default_factory=list, max_length=MAX_FILTERS)
    group_by: list[str] = Field(default_factory=list, max_length=MAX_GROUP_BY)
    aggregations: list[AggregationSpec] = Field(default_factory=list, max_length=MAX_AGGREGATIONS)
    target_columns: list[str] = Field(default_factory=list, max_length=MAX_TARGET_COLUMNS)
    date_column: str | None = Field(default=None, max_length=120)
    date_interval: DateInterval | None = None
    sort_by: SortSpec | None = None
    limit: int = Field(default=20, ge=1, le=MAX_LIMIT_ROWS)
    top_n: int | None = Field(default=None, ge=1, le=100)
    anomaly_method: AnomalyMethod = "iqr"
    anomaly_threshold: float = Field(default=1.5, ge=0.5, le=10.0)
    chart: ChartConfig = Field(default_factory=ChartConfig)
    include_table: bool = True
    confidence: float = Field(default=0.85, ge=0.0, le=1.0)
    clarification_question: str | None = Field(default=None, max_length=500)
    refusal_reason: str | None = Field(default=None, max_length=500)
    reasoning_note: str | None = Field(default=None, max_length=300)

    @field_validator("date_column", "clarification_question", "refusal_reason", "reasoning_note")
    @classmethod
    def strip_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None

    @field_validator("group_by", "target_columns")
    @classmethod
    def strip_string_list(cls, values: list[str]) -> list[str]:
        cleaned: list[str] = []
        for item in values:
            val = item.strip()
            if not val:
                raise ValueError("column list entries must not be blank")
            cleaned.append(val)
        return cleaned

    @model_validator(mode="after")
    def validate_intent_consistency(self) -> "AnalysisPlan":
        if self.intent_status == "ready" and self.operation is None:
            raise ValueError("operation is required when intent_status is 'ready'")
        if self.intent_status == "clarification_needed" and not self.clarification_question:
            self.clarification_question = (
                "Could you clarify which column or metric you would like to analyze?"
            )
        if self.intent_status in {"unsupported", "rejected_unsafe"} and not self.refusal_reason:
            self.refusal_reason = (
                "This request cannot be executed safely with approved analytics operations."
            )
        return self


class NumericStats(BaseModel):
    """Descriptive statistics for a numeric column."""

    model_config = ConfigDict(extra="forbid")

    min: float | None = None
    max: float | None = None
    mean: float | None = None
    median: float | None = None
    std: float | None = None
    q25: float | None = None
    q75: float | None = None
    sum: float | None = None


class DatetimeStats(BaseModel):
    """Range summary for a datetime column."""

    model_config = ConfigDict(extra="forbid")

    min_date: str | None = None
    max_date: str | None = None
    span_days: int | None = None


class CategoryCount(BaseModel):
    """Top distinct value count entry."""

    model_config = ConfigDict(extra="forbid")

    value: str
    count: int = Field(..., ge=0)


class ColumnProfile(BaseModel):
    """Deterministic profile of a single column."""

    model_config = ConfigDict(extra="forbid")

    name: str
    original_name: str
    inferred_type: InferredColumnType
    raw_dtype: str
    non_null_count: int = Field(..., ge=0)
    null_count: int = Field(..., ge=0)
    null_pct: float = Field(..., ge=0.0, le=100.0)
    distinct_count: int = Field(..., ge=0)
    sample_values: list[str] = Field(default_factory=list)
    numeric_stats: NumericStats | None = None
    datetime_stats: DatetimeStats | None = None
    top_values: list[CategoryCount] = Field(default_factory=list)


class DatasetProfile(BaseModel):
    """Deterministic dataset-wide profiling summary."""

    model_config = ConfigDict(extra="forbid")

    row_count: int = Field(..., ge=0)
    column_count: int = Field(..., ge=0)
    duplicate_row_count: int = Field(..., ge=0)
    missing_cell_count: int = Field(..., ge=0)
    missing_cell_pct: float = Field(..., ge=0.0, le=100.0)
    total_cell_count: int = Field(..., ge=0)
    numeric_columns: list[str] = Field(default_factory=list)
    datetime_columns: list[str] = Field(default_factory=list)
    boolean_columns: list[str] = Field(default_factory=list)
    categorical_columns: list[str] = Field(default_factory=list)
    text_columns: list[str] = Field(default_factory=list)
    empty_columns: list[str] = Field(default_factory=list)
    sheet_name: str | None = None
    available_sheets: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    columns: list[ColumnProfile] = Field(default_factory=list)


class DatasetPreview(BaseModel):
    """Bounded paginated preview rows from a dataset."""

    model_config = ConfigDict(extra="forbid")

    columns: list[str] = Field(default_factory=list)
    rows: list[dict[str, ScalarValue]] = Field(default_factory=list)
    total_rows: int = Field(..., ge=0)
    offset: int = Field(..., ge=0)
    limit: int = Field(..., ge=1)


class KPIItem(BaseModel):
    """Key computed scalar metric rendered in results dashboard."""

    model_config = ConfigDict(extra="forbid")

    label: str
    value: ScalarValue
    formatted_value: str
    column: str | None = None
    aggregation: str | None = None


class TableResult(BaseModel):
    """Paginated tabular calculation output."""

    model_config = ConfigDict(extra="forbid")

    columns: list[str] = Field(default_factory=list)
    rows: list[dict[str, ScalarValue]] = Field(default_factory=list)
    total_rows: int = Field(..., ge=0)
    page: int = Field(default=1, ge=1)
    page_size: int = Field(default=25, ge=1)
    truncated: bool = False


class PlotlyTrace(BaseModel):
    """Strictly typed Plotly-compatible trace data (never raw JS/HTML)."""

    model_config = ConfigDict(extra="forbid")

    type: Literal["bar", "scatter", "pie", "histogram"]
    mode: Literal["lines+markers", "lines", "markers"] | None = None
    name: str | None = None
    x: list[ScalarValue] = Field(default_factory=list)
    y: list[float | None] = Field(default_factory=list)
    labels: list[str] = Field(default_factory=list)
    values: list[float] = Field(default_factory=list)
    text: list[str] = Field(default_factory=list)


class ChartSpec(BaseModel):
    """Validated chart specification containing Plotly-compatible figure data."""

    model_config = ConfigDict(extra="forbid")

    chart_type: Literal["bar", "line", "pie", "histogram", "scatter"]
    title: str
    x_label: str | None = None
    y_label: str | None = None
    point_count: int = Field(..., ge=0)
    truncated: bool = False
    traces: list[PlotlyTrace] = Field(default_factory=list)
    layout: dict[str, Any] = Field(default_factory=dict)


class ProvenanceInfo(BaseModel):
    """Dataset and column provenance for a calculated analytics result."""

    model_config = ConfigDict(extra="forbid")

    dataset_id: str | None = None
    filename: str | None = None
    sheet_name: str | None = None
    content_sha256: str | None = None
    columns_used: list[str] = Field(default_factory=list)
    rows_analyzed: int = Field(default=0, ge=0)
    rows_after_filter: int = Field(default=0, ge=0)
    operation: str | None = None


class ExecutionMetadata(BaseModel):
    """Operational telemetry for one analytics query execution."""

    model_config = ConfigDict(extra="forbid")

    sandbox_mode: str = "subprocess"
    model_used: str | None = None
    prompt_version: str | None = None
    latency_ms: int = Field(default=0, ge=0)
    execution_ms: int = Field(default=0, ge=0)
    cache_hit: bool = False
    result_row_count: int = Field(default=0, ge=0)
    truncated: bool = False
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    diagnostic_code: str | None = None


class AnalyticsQueryResponse(BaseModel):
    """Structured result returned for every analytics query."""

    model_config = ConfigDict(extra="forbid")

    query_id: str | None = None
    dataset_id: str
    question: str
    status: AnalyticsQueryStatus
    summary: str
    clarification_question: str | None = None
    plan: AnalysisPlan | None = None
    kpis: list[KPIItem] = Field(default_factory=list)
    table: TableResult | None = None
    chart: ChartSpec | None = None
    metrics: dict[str, Any] = Field(default_factory=dict)
    provenance: ProvenanceInfo
    execution: ExecutionMetadata
    warnings: list[str] = Field(default_factory=list)
    handoff_required: bool = False
    handoff_reason: str | None = None
    created_at: datetime | None = None


class SandboxRequest(BaseModel):
    """Typed IPC payload sent from host process to isolated analytics worker."""

    model_config = ConfigDict(extra="forbid")

    dataset_path: str
    file_type: Literal["csv", "xlsx"]
    sheet_name: str | None = None
    plan: AnalysisPlan
    table_page: int = Field(default=1, ge=1)
    table_page_size: int = Field(default=25, ge=1, le=200)
    max_rows: int = Field(..., ge=1)
    max_columns: int = Field(..., ge=1)
    max_cells: int = Field(..., ge=1)
    max_sheets: int = Field(..., ge=1)
    max_zip_ratio: float = Field(..., ge=1.0)
    max_zip_uncompressed_bytes: int = Field(..., ge=1024)
    max_result_rows: int = Field(..., ge=1)
    max_chart_points: int = Field(..., ge=1)


class SandboxResult(BaseModel):
    """Typed IPC result returned by isolated analytics worker."""

    model_config = ConfigDict(extra="forbid")

    ok: bool
    summary: str = ""
    kpis: list[KPIItem] = Field(default_factory=list)
    table: TableResult | None = None
    chart: ChartSpec | None = None
    metrics: dict[str, Any] = Field(default_factory=dict)
    columns_used: list[str] = Field(default_factory=list)
    rows_analyzed: int = 0
    rows_after_filter: int = 0
    warnings: list[str] = Field(default_factory=list)
    execution_ms: int = 0
    error_code: str | None = None
    error_message: str | None = None
