"""Strict FastAPI request/response schemas for ``/api/v1/analytics``."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.agents.analytics_agent.schemas import (
    AnalyticsQueryResponse,
    DatasetPreview,
    DatasetProfile,
)
from app.database.models import AnalyticsDataset, AnalyticsQuery
from app.schemas.agent import MAX_QUERY_LENGTH


class AnalyticsPrincipalInfoResponse(BaseModel):
    """Caller identity and analytics permission flags derived from verified JWT."""

    model_config = ConfigDict(extra="forbid")

    actor_id: str
    workspace_id: str
    roles: list[str]
    can_read_datasets: bool
    can_upload_datasets: bool
    can_query_datasets: bool
    can_delete_datasets: bool


class DatasetSummaryResponse(BaseModel):
    """Metadata summary for one uploaded dataset."""

    model_config = ConfigDict(extra="forbid")

    id: str
    workspace_id: str
    original_filename: str
    file_type: str
    file_size_bytes: int
    content_sha256: str
    sheet_name: str | None
    available_sheets: list[str]
    row_count: int
    column_count: int
    uploaded_by: str
    status: str
    created_at: datetime | None
    updated_at: datetime | None

    @classmethod
    def from_orm_record(cls, record: AnalyticsDataset) -> "DatasetSummaryResponse":
        return cls(
            id=record.id,
            workspace_id=record.workspace_id,
            original_filename=record.original_filename,
            file_type=record.file_type,
            file_size_bytes=record.file_size_bytes,
            content_sha256=record.content_sha256,
            sheet_name=record.sheet_name,
            available_sheets=list(record.available_sheets or []),
            row_count=record.row_count,
            column_count=record.column_count,
            uploaded_by=record.uploaded_by,
            status=record.status,
            created_at=record.created_at,
            updated_at=record.updated_at,
        )


class DatasetListResponse(BaseModel):
    """Paginated list of workspace datasets."""

    model_config = ConfigDict(extra="forbid")

    items: list[DatasetSummaryResponse]
    total: int
    limit: int
    offset: int


class DatasetDetailResponse(DatasetSummaryResponse):
    """Detailed dataset metadata including profile and optional preview."""

    profile: DatasetProfile
    preview: DatasetPreview | None = None


class DatasetProfileResponse(BaseModel):
    """Dataset profile endpoint response."""

    model_config = ConfigDict(extra="forbid")

    dataset_id: str
    filename: str
    sheet_name: str | None
    available_sheets: list[str]
    profile: DatasetProfile


class DatasetSheetsResponse(BaseModel):
    """Available worksheets for a dataset."""

    model_config = ConfigDict(extra="forbid")

    dataset_id: str
    file_type: str
    selected_sheet: str | None
    available_sheets: list[str]


class DatasetDeleteResponse(BaseModel):
    """Soft-deletion acknowledgement for a dataset."""

    model_config = ConfigDict(extra="forbid")

    dataset_id: str
    status: str


class AnalyticsQueryRequest(BaseModel):
    """Validated natural-language analytics request payload."""

    model_config = ConfigDict(extra="forbid")

    question: str = Field(..., min_length=1, max_length=MAX_QUERY_LENGTH)
    sheet_name: str | None = Field(default=None, max_length=128)
    table_page: int = Field(default=1, ge=1)
    table_page_size: int = Field(default=25, ge=1, le=200)
    bypass_cache: bool = False

    @field_validator("question")
    @classmethod
    def strip_question(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("question must not be blank")
        return cleaned

    @field_validator("sheet_name")
    @classmethod
    def strip_sheet(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None


class QueryHistoryItemResponse(BaseModel):
    """Summary entry in dataset query history."""

    model_config = ConfigDict(extra="forbid")

    id: str
    dataset_id: str
    actor_id: str
    question: str
    status: str
    summary: str | None
    operation: str | None
    chart_type: str | None
    result_row_count: int | None
    cache_hit: bool
    model_used: str | None
    prompt_version: str | None
    latency_ms: int | None
    error_code: str | None
    error_message: str | None
    created_at: datetime | None

    @classmethod
    def from_orm_record(cls, record: AnalyticsQuery) -> "QueryHistoryItemResponse":
        meta = record.result_meta_json or {}
        plan = record.normalized_plan_json or {}
        return cls(
            id=record.id,
            dataset_id=record.dataset_id,
            actor_id=record.actor_id,
            question=record.question,
            status=record.status,
            summary=record.summary,
            operation=meta.get("operation") or plan.get("operation"),
            chart_type=meta.get("chart_type"),
            result_row_count=meta.get("result_row_count"),
            cache_hit=bool(meta.get("cache_hit", False)),
            model_used=record.model_used,
            prompt_version=record.prompt_version,
            latency_ms=record.latency_ms,
            error_code=record.error_code,
            error_message=record.error_message,
            created_at=record.created_at,
        )


class QueryHistoryDetailResponse(QueryHistoryItemResponse):
    """Query history item including bounded stored result payload."""

    plan: dict[str, Any] | None = None
    result: AnalyticsQueryResponse | None = None


class QueryHistoryListResponse(BaseModel):
    """Paginated query history response."""

    model_config = ConfigDict(extra="forbid")

    items: list[QueryHistoryItemResponse]
    total: int
    limit: int
    offset: int


class OperationsStreamCount(BaseModel):
    """Live vs completed request counts for one workspace workflow stream."""

    model_config = ConfigDict(extra="forbid")

    key: str
    label: str
    live: int
    completed: int


class OperationsDailyPoint(BaseModel):
    """One UTC calendar day bucket of live vs completed requests."""

    model_config = ConfigDict(extra="forbid")

    date: str
    live: int
    completed: int


class OperationsMetricsResponse(BaseModel):
    """Workspace-scoped live vs completed request counts for Analytics Agent charts."""

    model_config = ConfigDict(extra="forbid")

    workspace_id: str
    live_requests: int
    completed_requests: int
    total_requests: int
    completion_rate_pct: float
    pending_sales_callbacks: int
    streams: list[OperationsStreamCount]
    daily: list[OperationsDailyPoint]
