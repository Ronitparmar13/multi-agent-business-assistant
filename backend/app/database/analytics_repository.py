"""Workspace-scoped repositories for Analytics datasets and query history.

Security invariant: every read, list, update, and soft-delete requires a
non-empty ``workspace_id`` (max 64 chars) and filters strictly by it.
Transaction ownership remains with the caller; functions flush but never commit.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.database.models import (
    AnalyticsDataset,
    AnalyticsDatasetStatus,
    AnalyticsQuery,
)

MAX_WORKSPACE_ID_LENGTH = 64


def _require_workspace_id(workspace_id: str) -> str:
    if not isinstance(workspace_id, str):
        raise ValueError("workspace_id must be a string")
    ws = workspace_id.strip()
    if not ws:
        raise ValueError("workspace_id must not be blank")
    if len(ws) > MAX_WORKSPACE_ID_LENGTH:
        raise ValueError(f"workspace_id must be at most {MAX_WORKSPACE_ID_LENGTH} characters")
    return ws


def create_dataset(
    session: Session,
    *,
    workspace_id: str,
    original_filename: str,
    storage_key: str,
    file_type: str,
    file_size_bytes: int,
    content_sha256: str,
    sheet_name: str | None,
    available_sheets: list[str],
    row_count: int,
    column_count: int,
    schema_json: dict[str, Any],
    profile_json: dict[str, Any],
    uploaded_by: str,
) -> AnalyticsDataset:
    ws = _require_workspace_id(workspace_id)
    record = AnalyticsDataset(
        workspace_id=ws,
        original_filename=original_filename[:255],
        storage_key=storage_key,
        file_type=file_type,
        file_size_bytes=file_size_bytes,
        content_sha256=content_sha256,
        sheet_name=sheet_name[:128] if sheet_name else None,
        available_sheets=list(available_sheets),
        row_count=row_count,
        column_count=column_count,
        schema_json=schema_json,
        profile_json=profile_json,
        uploaded_by=uploaded_by[:128],
        status=AnalyticsDatasetStatus.READY.value,
    )
    session.add(record)
    session.flush()
    return record


def get_dataset(
    session: Session,
    *,
    workspace_id: str,
    dataset_id: str,
    include_deleted: bool = False,
) -> AnalyticsDataset | None:
    ws = _require_workspace_id(workspace_id)
    if not dataset_id or not isinstance(dataset_id, str):
        return None
    stmt = select(AnalyticsDataset).where(
        AnalyticsDataset.id == dataset_id,
        AnalyticsDataset.workspace_id == ws,
    )
    if not include_deleted:
        stmt = stmt.where(AnalyticsDataset.status == AnalyticsDatasetStatus.READY.value)
    return session.execute(stmt).scalar_one_or_none()


def list_datasets(
    session: Session,
    *,
    workspace_id: str,
    search: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list[AnalyticsDataset]:
    ws = _require_workspace_id(workspace_id)
    stmt = select(AnalyticsDataset).where(
        AnalyticsDataset.workspace_id == ws,
        AnalyticsDataset.status == AnalyticsDatasetStatus.READY.value,
    )
    if search and search.strip():
        pattern = f"%{search.strip()}%"
        stmt = stmt.where(AnalyticsDataset.original_filename.ilike(pattern))
    stmt = (
        stmt.order_by(AnalyticsDataset.created_at.desc())
        .offset(max(0, offset))
        .limit(max(1, min(100, limit)))
    )
    return list(session.execute(stmt).scalars().all())


def count_datasets(
    session: Session,
    *,
    workspace_id: str,
    search: str | None = None,
) -> int:
    ws = _require_workspace_id(workspace_id)
    stmt = select(func.count(AnalyticsDataset.id)).where(
        AnalyticsDataset.workspace_id == ws,
        AnalyticsDataset.status == AnalyticsDatasetStatus.READY.value,
    )
    if search and search.strip():
        pattern = f"%{search.strip()}%"
        stmt = stmt.where(AnalyticsDataset.original_filename.ilike(pattern))
    return int(session.execute(stmt).scalar_one())


def soft_delete_dataset(
    session: Session,
    *,
    workspace_id: str,
    dataset_id: str,
) -> AnalyticsDataset | None:
    record = get_dataset(session, workspace_id=workspace_id, dataset_id=dataset_id)
    if record is None:
        return None
    record.status = AnalyticsDatasetStatus.DELETED.value
    record.deleted_at = datetime.now(timezone.utc)
    session.flush()
    return record


def create_query_record(
    session: Session,
    *,
    workspace_id: str,
    dataset_id: str,
    actor_id: str,
    question: str,
    normalized_plan_json: dict[str, Any] | None,
    cache_key: str | None,
    status: str,
    summary: str | None,
    result_meta_json: dict[str, Any] | None,
    result_payload_json: dict[str, Any] | None,
    model_used: str | None,
    prompt_version: str | None,
    latency_ms: int | None,
    error_code: str | None,
    error_message: str | None,
) -> AnalyticsQuery:
    ws = _require_workspace_id(workspace_id)
    entry = AnalyticsQuery(
        workspace_id=ws,
        dataset_id=dataset_id,
        actor_id=actor_id[:128],
        question=question[:10_000],
        normalized_plan_json=normalized_plan_json,
        cache_key=cache_key[:64] if cache_key else None,
        status=status,
        summary=summary[:2_000] if summary else None,
        result_meta_json=result_meta_json,
        result_payload_json=result_payload_json,
        model_used=model_used[:128] if model_used else None,
        prompt_version=prompt_version[:64] if prompt_version else None,
        latency_ms=latency_ms,
        error_code=error_code[:64] if error_code else None,
        error_message=error_message[:1_000] if error_message else None,
    )
    session.add(entry)
    session.flush()
    return entry


def get_query_record(
    session: Session,
    *,
    workspace_id: str,
    dataset_id: str,
    query_id: str,
) -> AnalyticsQuery | None:
    ws = _require_workspace_id(workspace_id)
    if not query_id or not dataset_id:
        return None
    stmt = select(AnalyticsQuery).where(
        AnalyticsQuery.id == query_id,
        AnalyticsQuery.dataset_id == dataset_id,
        AnalyticsQuery.workspace_id == ws,
    )
    return session.execute(stmt).scalar_one_or_none()


def list_query_records(
    session: Session,
    *,
    workspace_id: str,
    dataset_id: str,
    limit: int = 50,
    offset: int = 0,
) -> list[AnalyticsQuery]:
    ws = _require_workspace_id(workspace_id)
    stmt = (
        select(AnalyticsQuery)
        .where(
            AnalyticsQuery.workspace_id == ws,
            AnalyticsQuery.dataset_id == dataset_id,
        )
        .order_by(AnalyticsQuery.created_at.desc())
        .offset(max(0, offset))
        .limit(max(1, min(100, limit)))
    )
    return list(session.execute(stmt).scalars().all())


def count_query_records(
    session: Session,
    *,
    workspace_id: str,
    dataset_id: str,
) -> int:
    ws = _require_workspace_id(workspace_id)
    stmt = select(func.count(AnalyticsQuery.id)).where(
        AnalyticsQuery.workspace_id == ws,
        AnalyticsQuery.dataset_id == dataset_id,
    )
    return int(session.execute(stmt).scalar_one())
