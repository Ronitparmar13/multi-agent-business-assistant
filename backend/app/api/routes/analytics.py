"""Versioned FastAPI routes for the Analytics Agent (``/api/v1/analytics``)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Response,
    UploadFile,
    status,
)
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.agents.analytics_agent.auth import (
    ANALYTICS_DELETE_ROLES,
    ANALYTICS_QUERY_ROLES,
    ANALYTICS_READ_ROLES,
    ANALYTICS_UPLOAD_ROLES,
    AnalyticsAuthorizationError,
    authorize_analytics_read,
)
from app.agents.analytics_agent.cache import AnalyticsQueryCache
from app.agents.analytics_agent.planner import AnalyticsLLMFn
from app.agents.analytics_agent.schemas import AnalyticsQueryResponse, DatasetPreview, DatasetProfile
from app.agents.analytics_agent.service import (
    DatasetNotFoundError,
    QueryNotFoundError,
    cleanup_uncommitted_upload,
    export_query_result_csv,
    finalize_deleted_dataset_cleanup,
    get_dataset_preview,
    get_dataset_profile,
    remove_dataset,
    run_dataset_query,
    upload_dataset,
)
from app.agents.sales_agent.auth import ActorContext
from app.api.dependencies import (
    get_analytics_llm_fn,
    get_analytics_query_cache,
    get_analytics_storage_dir,
    get_current_actor,
    get_request_id,
    get_runtime_settings,
    make_rate_limit_checker,
)
from app.api.schemas.analytics import (
    AnalyticsPrincipalInfoResponse,
    AnalyticsQueryRequest,
    DatasetDeleteResponse,
    DatasetDetailResponse,
    DatasetListResponse,
    DatasetProfileResponse,
    DatasetSheetsResponse,
    DatasetSummaryResponse,
    OperationsDailyPoint,
    OperationsMetricsResponse,
    OperationsStreamCount,
    QueryHistoryDetailResponse,
    QueryHistoryItemResponse,
    QueryHistoryListResponse,
)
from app.core.config import Settings
from app.core.security import record_audit_event
from app.database.analytics_repository import (
    count_datasets,
    count_query_records,
    get_dataset,
    get_query_record,
    list_datasets,
    list_query_records,
)
from app.database.session import get_db
from app.tools.analytics.validation import DatasetValidationError

router = APIRouter(prefix="/api/v1/analytics", tags=["analytics"])

_limit_upload = make_rate_limit_checker(
    action="analytics_dataset_upload",
    limit_attr="rate_limit_analytics_upload_per_window",
)
_limit_query = make_rate_limit_checker(
    action="analytics_dataset_query",
    limit_attr="rate_limit_analytics_query_per_window",
)

_UPLOAD_CHUNK_BYTES = 1024 * 1024


def _commit_or_503(db: Session) -> None:
    try:
        db.commit()
    except SQLAlchemyError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database error while saving analytics state.",
        ) from None


def _raise_for_analytics_error(exc: Exception) -> None:
    if isinstance(exc, AnalyticsAuthorizationError):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have permission to perform this analytics action.",
        ) from None
    if isinstance(exc, (DatasetNotFoundError, QueryNotFoundError)):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Requested analytics resource not found.",
        ) from None
    if isinstance(exc, DatasetValidationError):
        if exc.code == "file_too_large":
            raise HTTPException(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                detail=str(exc),
            ) from None
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from None
    raise exc


async def _read_bounded_upload(upload: UploadFile, max_bytes: int) -> bytes:
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await upload.read(_UPLOAD_CHUNK_BYTES)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise HTTPException(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                detail=f"Uploaded file exceeds maximum allowed size of {max_bytes // (1024 * 1024)} MB.",
            )
        chunks.append(chunk)
    return b"".join(chunks)


@router.get("/me", response_model=AnalyticsPrincipalInfoResponse)
def get_analytics_me(
    actor: ActorContext = Depends(get_current_actor),
) -> AnalyticsPrincipalInfoResponse:
    roles = sorted(actor.roles)
    role_set = set(roles)
    return AnalyticsPrincipalInfoResponse(
        actor_id=actor.actor_id,
        workspace_id=actor.workspace_id,
        roles=roles,
        can_read_datasets=bool(role_set & ANALYTICS_READ_ROLES),
        can_upload_datasets=bool(role_set & ANALYTICS_UPLOAD_ROLES),
        can_query_datasets=bool(role_set & ANALYTICS_QUERY_ROLES),
        can_delete_datasets=bool(role_set & ANALYTICS_DELETE_ROLES),
    )


@router.get("/operations-metrics", response_model=OperationsMetricsResponse)
def get_operations_metrics(
    actor: ActorContext = Depends(get_current_actor),
    db: Session = Depends(get_db),
) -> OperationsMetricsResponse:
    """Return real workspace-scoped live vs completed request counts for dashboard charts."""
    from datetime import datetime, timedelta, timezone

    from sqlalchemy import select

    from app.database.models import (
        AnalyticsQuery,
        AnalyticsQueryStatus,
        HandoffStatus,
        HandoffTicket,
        Lead,
        LeadStatus,
    )

    try:
        ws = authorize_analytics_read(actor, actor.workspace_id, action="operations_metrics")
    except AnalyticsAuthorizationError as exc:
        _raise_for_analytics_error(exc)

    now_utc = datetime.now(timezone.utc)
    days = [(now_utc - timedelta(days=offset)).date() for offset in range(6, -1, -1)]
    daily_live = {d.isoformat(): 0 for d in days}
    daily_completed = {d.isoformat(): 0 for d in days}

    def _bucket(created_at: datetime | None, *, is_live: bool) -> None:
        if created_at is None:
            return
        day_key = created_at.date().isoformat()
        if day_key in daily_live:
            if is_live:
                daily_live[day_key] += 1
            else:
                daily_completed[day_key] += 1

    # 1. Sales leads & chat callback/order requests
    leads = db.execute(
        select(Lead.status, Lead.source, Lead.created_at).where(Lead.workspace_id == ws)
    ).all()
    sales_live = 0
    sales_completed = 0
    pending_callbacks = 0
    for st, src, created in leads:
        is_live = st == LeadStatus.NEW.value
        if is_live:
            sales_live += 1
            if src in {"chat_order", "chat_callback"}:
                pending_callbacks += 1
        else:
            sales_completed += 1
        _bucket(created, is_live=is_live)

    # 2. Analytics query runs
    queries = db.execute(
        select(AnalyticsQuery.status, AnalyticsQuery.created_at).where(
            AnalyticsQuery.workspace_id == ws
        )
    ).all()
    analytics_live = 0
    analytics_completed = 0
    live_query_statuses = {
        AnalyticsQueryStatus.PENDING.value,
        AnalyticsQueryStatus.RUNNING.value,
    } if hasattr(AnalyticsQueryStatus, "PENDING") else set()
    for st, created in queries:
        is_live = st in live_query_statuses
        if is_live:
            analytics_live += 1
        else:
            analytics_completed += 1
        _bucket(created, is_live=is_live)

    # 3. Human hand-off tickets
    tickets = db.execute(
        select(HandoffTicket.status, HandoffTicket.created_at).where(
            HandoffTicket.workspace_id == ws
        )
    ).all()
    handoff_live = 0
    handoff_completed = 0
    open_handoff_statuses = {HandoffStatus.OPEN.value, HandoffStatus.IN_REVIEW.value}
    for st, created in tickets:
        is_live = st in open_handoff_statuses
        if is_live:
            handoff_live += 1
        else:
            handoff_completed += 1
        _bucket(created, is_live=is_live)

    total_live = sales_live + analytics_live + handoff_live
    total_completed = sales_completed + analytics_completed + handoff_completed
    total = total_live + total_completed
    completion_rate = round((total_completed / total) * 100.0, 1) if total > 0 else 0.0

    return OperationsMetricsResponse(
        workspace_id=ws,
        live_requests=total_live,
        completed_requests=total_completed,
        total_requests=total,
        completion_rate_pct=completion_rate,
        pending_sales_callbacks=pending_callbacks,
        streams=[
            OperationsStreamCount(
                key="sales",
                label="Sales & Callbacks",
                live=sales_live,
                completed=sales_completed,
            ),
            OperationsStreamCount(
                key="analytics",
                label="Analytics Queries",
                live=analytics_live,
                completed=analytics_completed,
            ),
            OperationsStreamCount(
                key="handoffs",
                label="Hand-offs",
                live=handoff_live,
                completed=handoff_completed,
            ),
        ],
        daily=[
            OperationsDailyPoint(
                date=d.isoformat(),
                live=daily_live[d.isoformat()],
                completed=daily_completed[d.isoformat()],
            )
            for d in days
        ],
    )


@router.post(
    "/datasets",
    response_model=DatasetDetailResponse,
    status_code=status.HTTP_201_CREATED,
)
async def upload_dataset_endpoint(
    file: UploadFile = File(...),
    sheet_name: str | None = Form(default=None),
    actor: ActorContext = Depends(get_current_actor),
    _rate: None = Depends(_limit_upload),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_runtime_settings),
    storage_dir: Path | None = Depends(get_analytics_storage_dir),
    request_id: str | None = Depends(get_request_id),
) -> DatasetDetailResponse:
    max_bytes = int(settings.analytics_max_upload_size_mb) * 1024 * 1024
    try:
        content = await _read_bounded_upload(file, max_bytes)
        record = upload_dataset(
            db,
            actor=actor,
            filename=file.filename,
            content=content,
            sheet_name=sheet_name,
            settings=settings,
            storage_dir=storage_dir,
            request_id=request_id,
        )
    except HTTPException:
        db.rollback()
        record_audit_event(
            db,
            actor=actor,
            action="analytics.dataset.upload",
            resource_type="analytics_dataset",
            outcome="rejected",
            request_id=request_id,
            details={"reason": "file_too_large"},
        )
        try:
            db.commit()
        except SQLAlchemyError:
            db.rollback()
        raise
    except Exception as exc:
        db.rollback()
        record_audit_event(
            db,
            actor=actor,
            action="analytics.dataset.upload",
            resource_type="analytics_dataset",
            outcome="denied" if isinstance(exc, AnalyticsAuthorizationError) else "failed",
            request_id=request_id,
            details={"error_type": type(exc).__name__},
        )
        try:
            db.commit()
        except SQLAlchemyError:
            db.rollback()
        _raise_for_analytics_error(exc)
    finally:
        await file.close()

    record_audit_event(
        db,
        actor=actor,
        action="analytics.dataset.upload",
        resource_type="analytics_dataset",
        resource_id=record.id,
        outcome="created",
        request_id=request_id,
        details={
            "file_type": record.file_type,
            "file_size_bytes": record.file_size_bytes,
            "row_count": record.row_count,
            "column_count": record.column_count,
        },
    )
    dataset_id_val = record.id
    dataset_ws = record.workspace_id
    dataset_storage_key = record.storage_key
    dataset_file_type = record.file_type
    try:
        db.commit()
    except SQLAlchemyError:
        db.rollback()
        cleanup_uncommitted_upload(
            db,
            workspace_id=dataset_ws,
            dataset_id=dataset_id_val,
            storage_key=dataset_storage_key,
            file_type=dataset_file_type,
            settings=settings,
            storage_dir=storage_dir,
            request_id=request_id,
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database error while saving analytics state.",
        ) from None

    summary = DatasetSummaryResponse.from_orm_record(record)
    profile = DatasetProfile.model_validate(record.profile_json)
    preview: DatasetPreview | None = None
    try:
        _, preview = get_dataset_preview(
            db,
            actor=actor,
            dataset_id=record.id,
            offset=0,
            limit=25,
            settings=settings,
            storage_dir=storage_dir,
        )
    except Exception:
        preview = None

    return DatasetDetailResponse(
        **summary.model_dump(),
        profile=profile,
        preview=preview,
    )


@router.get("/datasets", response_model=DatasetListResponse)
def list_datasets_endpoint(
    search: str | None = Query(default=None, max_length=120),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    actor: ActorContext = Depends(get_current_actor),
    db: Session = Depends(get_db),
) -> DatasetListResponse:
    try:
        ws = authorize_analytics_read(actor, action="analytics.dataset.list")
    except Exception as exc:
        _raise_for_analytics_error(exc)
        raise  # pragma: no cover

    items = list_datasets(db, workspace_id=ws, search=search, limit=limit, offset=offset)
    total = count_datasets(db, workspace_id=ws, search=search)
    return DatasetListResponse(
        items=[DatasetSummaryResponse.from_orm_record(r) for r in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/datasets/{dataset_id}", response_model=DatasetDetailResponse)
def get_dataset_endpoint(
    dataset_id: str,
    include_preview: bool = Query(default=True),
    preview_rows: int = Query(default=25, ge=1, le=100),
    sheet_name: str | None = Query(default=None, max_length=128),
    actor: ActorContext = Depends(get_current_actor),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_runtime_settings),
    storage_dir: Path | None = Depends(get_analytics_storage_dir),
) -> DatasetDetailResponse:
    try:
        record, profile = get_dataset_profile(
            db,
            actor=actor,
            dataset_id=dataset_id,
            sheet_name=sheet_name,
            settings=settings,
            storage_dir=storage_dir,
        )
        preview = (
            get_dataset_preview(
                db,
                actor=actor,
                dataset_id=dataset_id,
                sheet_name=sheet_name,
                offset=0,
                limit=preview_rows,
                settings=settings,
                storage_dir=storage_dir,
            )[1]
            if include_preview
            else None
        )
    except Exception as exc:
        _raise_for_analytics_error(exc)
        raise  # pragma: no cover

    summary = DatasetSummaryResponse.from_orm_record(record)
    return DatasetDetailResponse(**summary.model_dump(), profile=profile, preview=preview)


@router.get("/datasets/{dataset_id}/preview", response_model=DatasetPreview)
def preview_dataset_endpoint(
    dataset_id: str,
    sheet_name: str | None = Query(default=None, max_length=128),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=25, ge=1, le=100),
    actor: ActorContext = Depends(get_current_actor),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_runtime_settings),
    storage_dir: Path | None = Depends(get_analytics_storage_dir),
) -> DatasetPreview:
    try:
        _, preview = get_dataset_preview(
            db,
            actor=actor,
            dataset_id=dataset_id,
            sheet_name=sheet_name,
            offset=offset,
            limit=limit,
            settings=settings,
            storage_dir=storage_dir,
        )
    except Exception as exc:
        _raise_for_analytics_error(exc)
        raise  # pragma: no cover
    return preview


@router.get("/datasets/{dataset_id}/profile", response_model=DatasetProfileResponse)
def profile_dataset_endpoint(
    dataset_id: str,
    sheet_name: str | None = Query(default=None, max_length=128),
    actor: ActorContext = Depends(get_current_actor),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_runtime_settings),
    storage_dir: Path | None = Depends(get_analytics_storage_dir),
) -> DatasetProfileResponse:
    try:
        record, profile = get_dataset_profile(
            db,
            actor=actor,
            dataset_id=dataset_id,
            sheet_name=sheet_name,
            settings=settings,
            storage_dir=storage_dir,
        )
    except Exception as exc:
        _raise_for_analytics_error(exc)
        raise  # pragma: no cover
    return DatasetProfileResponse(
        dataset_id=record.id,
        filename=record.original_filename,
        sheet_name=profile.sheet_name,
        available_sheets=profile.available_sheets,
        profile=profile,
    )


@router.get("/datasets/{dataset_id}/sheets", response_model=DatasetSheetsResponse)
def sheets_dataset_endpoint(
    dataset_id: str,
    actor: ActorContext = Depends(get_current_actor),
    db: Session = Depends(get_db),
) -> DatasetSheetsResponse:
    try:
        ws = authorize_analytics_read(actor, action="analytics.dataset.sheets")
    except Exception as exc:
        _raise_for_analytics_error(exc)
        raise  # pragma: no cover
    record = get_dataset(db, workspace_id=ws, dataset_id=dataset_id)
    if record is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Requested analytics resource not found.",
        )
    return DatasetSheetsResponse(
        dataset_id=record.id,
        file_type=record.file_type,
        selected_sheet=record.sheet_name,
        available_sheets=list(record.available_sheets or []),
    )


@router.delete("/datasets/{dataset_id}", response_model=DatasetDeleteResponse)
def delete_dataset_endpoint(
    dataset_id: str,
    actor: ActorContext = Depends(get_current_actor),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_runtime_settings),
    storage_dir: Path | None = Depends(get_analytics_storage_dir),
    cache: AnalyticsQueryCache | None = Depends(get_analytics_query_cache),
    request_id: str | None = Depends(get_request_id),
) -> DatasetDeleteResponse:
    try:
        record = remove_dataset(
            db,
            actor=actor,
            dataset_id=dataset_id,
            settings=settings,
            storage_dir=storage_dir,
            cache=cache,
            commit=False,
            request_id=request_id,
        )
    except Exception as exc:
        db.rollback()
        record_audit_event(
            db,
            actor=actor,
            action="analytics.dataset.delete",
            resource_type="analytics_dataset",
            resource_id=dataset_id,
            outcome="denied" if isinstance(exc, AnalyticsAuthorizationError) else "failed",
            request_id=request_id,
            details={"error_type": type(exc).__name__},
        )
        try:
            db.commit()
        except SQLAlchemyError:
            db.rollback()
        _raise_for_analytics_error(exc)
        raise  # pragma: no cover

    deleted_id = record.id
    deleted_ws = record.workspace_id
    deleted_storage_key = record.storage_key
    deleted_file_type = record.file_type
    deleted_status = record.status
    record_audit_event(
        db,
        actor=actor,
        action="analytics.dataset.delete",
        resource_type="analytics_dataset",
        resource_id=deleted_id,
        outcome="deleted",
        request_id=request_id,
    )
    # Commit soft deletion BEFORE cache invalidation and physical file removal
    # so a DB commit failure can never destroy a live dataset's file.
    _commit_or_503(db)
    finalize_deleted_dataset_cleanup(
        workspace_id=deleted_ws,
        dataset_id=deleted_id,
        storage_key=deleted_storage_key,
        file_type=deleted_file_type,
        settings=settings,
        storage_dir=storage_dir,
        cache=cache,
        db=db,
        actor=actor,
        request_id=request_id,
    )
    return DatasetDeleteResponse(dataset_id=deleted_id, status=deleted_status)


@router.post("/datasets/{dataset_id}/queries", response_model=AnalyticsQueryResponse)
def run_query_endpoint(
    dataset_id: str,
    payload: AnalyticsQueryRequest,
    actor: ActorContext = Depends(get_current_actor),
    _rate: None = Depends(_limit_query),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_runtime_settings),
    llm_fn: AnalyticsLLMFn | None = Depends(get_analytics_llm_fn),
    storage_dir: Path | None = Depends(get_analytics_storage_dir),
    cache: AnalyticsQueryCache | None = Depends(get_analytics_query_cache),
    request_id: str | None = Depends(get_request_id),
) -> AnalyticsQueryResponse:
    try:
        result = run_dataset_query(
            db,
            actor=actor,
            dataset_id=dataset_id,
            question=payload.question,
            sheet_name=payload.sheet_name,
            table_page=payload.table_page,
            table_page_size=payload.table_page_size,
            bypass_cache=payload.bypass_cache,
            llm_fn=llm_fn,
            settings=settings,
            storage_dir=storage_dir,
            cache=cache,
            request_id=request_id,
        )
    except Exception as exc:
        db.rollback()
        record_audit_event(
            db,
            actor=actor,
            action="analytics.query.run",
            resource_type="analytics_dataset",
            resource_id=dataset_id,
            outcome="denied" if isinstance(exc, AnalyticsAuthorizationError) else "failed",
            request_id=request_id,
            details={"error_type": type(exc).__name__},
        )
        try:
            db.commit()
        except SQLAlchemyError:
            db.rollback()
        _raise_for_analytics_error(exc)
        raise  # pragma: no cover

    record_audit_event(
        db,
        actor=actor,
        action="analytics.query.run",
        resource_type="analytics_query",
        resource_id=result.query_id,
        outcome=result.status,
        request_id=request_id,
        details={
            "dataset_id": dataset_id,
            "operation": result.provenance.operation,
            "cache_hit": result.execution.cache_hit,
            "latency_ms": result.execution.latency_ms,
        },
    )
    _commit_or_503(db)
    return result


@router.get("/datasets/{dataset_id}/queries", response_model=QueryHistoryListResponse)
def list_queries_endpoint(
    dataset_id: str,
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    actor: ActorContext = Depends(get_current_actor),
    db: Session = Depends(get_db),
) -> QueryHistoryListResponse:
    try:
        ws = authorize_analytics_read(actor, action="analytics.query.list")
    except Exception as exc:
        _raise_for_analytics_error(exc)
        raise  # pragma: no cover

    if get_dataset(db, workspace_id=ws, dataset_id=dataset_id) is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Requested analytics resource not found.",
        )

    items = list_query_records(db, workspace_id=ws, dataset_id=dataset_id, limit=limit, offset=offset)
    total = count_query_records(db, workspace_id=ws, dataset_id=dataset_id)
    return QueryHistoryListResponse(
        items=[QueryHistoryItemResponse.from_orm_record(r) for r in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/datasets/{dataset_id}/queries/{query_id}",
    response_model=QueryHistoryDetailResponse,
)
def get_query_detail_endpoint(
    dataset_id: str,
    query_id: str,
    actor: ActorContext = Depends(get_current_actor),
    db: Session = Depends(get_db),
) -> QueryHistoryDetailResponse:
    try:
        ws = authorize_analytics_read(actor, action="analytics.query.detail")
    except Exception as exc:
        _raise_for_analytics_error(exc)
        raise  # pragma: no cover

    if get_dataset(db, workspace_id=ws, dataset_id=dataset_id, include_deleted=False) is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Requested analytics resource not found.",
        )

    record = get_query_record(db, workspace_id=ws, dataset_id=dataset_id, query_id=query_id)
    if record is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Requested analytics resource not found.",
        )

    base = QueryHistoryItemResponse.from_orm_record(record)
    parsed_result: AnalyticsQueryResponse | None = None
    if isinstance(record.result_payload_json, dict):
        try:
            parsed_result = AnalyticsQueryResponse.model_validate(record.result_payload_json)
        except Exception:
            parsed_result = None
    return QueryHistoryDetailResponse(
        **base.model_dump(),
        plan=record.normalized_plan_json,
        result=parsed_result,
    )


@router.get("/datasets/{dataset_id}/queries/{query_id}/export")
def export_query_csv_endpoint(
    dataset_id: str,
    query_id: str,
    actor: ActorContext = Depends(get_current_actor),
    db: Session = Depends(get_db),
) -> Response:
    try:
        filename, csv_text = export_query_result_csv(
            db,
            actor=actor,
            dataset_id=dataset_id,
            query_id=query_id,
        )
    except Exception as exc:
        _raise_for_analytics_error(exc)
        raise  # pragma: no cover

    return Response(
        content=csv_text.encode("utf-8"),
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Content-Type-Options": "nosniff",
        },
    )
