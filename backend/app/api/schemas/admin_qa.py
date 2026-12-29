"""Pydantic schemas for Admin-only Testing & QA diagnostics endpoints."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

ComponentStatus = Literal["operational", "warning", "unavailable", "not_tested"]
QACheckStatus = Literal["pass", "fail", "skipped", "error"]


class ComponentHealthItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: str
    label: str
    status: ComponentStatus
    summary: str
    details: dict[str, Any] = Field(default_factory=dict)


class AdminPrincipalResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    actor_id: str
    workspace_id: str
    roles: list[str]
    is_admin: bool
    issuer: str
    audience: list[str]
    expires_at: datetime
    capabilities: dict[str, bool]


class AdminQAStatusResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    checked_at: datetime
    overall_status: ComponentStatus
    components: list[ComponentHealthItem]
    principal: AdminPrincipalResponse
    smtp_is_local_sandbox: bool
    llm_probe_executed: bool = False


class QACheckResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    category: str
    name: str
    status: QACheckStatus
    duration_ms: int = Field(ge=0)
    expected: str
    actual: str
    detail: str = ""
    request_id: str | None = None


class SecurityChecksResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    executed_at: datetime
    passed: int
    failed: int
    skipped: int
    errors: int
    checks: list[QACheckResult]


class SalesExtractPreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str = Field(..., min_length=1, max_length=10_000)


class SalesExtractPreviewResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    extraction_status: str
    persisted: bool = False
    fields: dict[str, Any]
    evidence: dict[str, str]
    rejected_fields: dict[str, str]
    errors: list[str]
    completeness_score: float
    completeness_rubric_version: str
    missing_fields: list[str]
    invalid_fields: list[str]
    qualification_score: float
    qualification_rubric_version: str
    qualification_breakdown: dict[str, Any]
    qualified_signals: list[str]
    missing_signals: list[str]
    auto_qualified: bool = False
    duration_ms: int = Field(ge=0)
    note: str = "Non-destructive preview only. No lead was saved to the database."


class SyntheticDatasetItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    filename: str
    title: str
    description: str
    row_count: int
    suggested_questions: list[str]
    csv_content: str


class SyntheticDatasetsResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[SyntheticDatasetItem]
