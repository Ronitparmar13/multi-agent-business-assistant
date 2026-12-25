"""Analytics workflow service coordinating auth, storage, planning, sandbox, and persistence."""

from __future__ import annotations

import csv
import io
import logging
import re
import time
from pathlib import Path
from typing import Any, Literal

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.agents.analytics_agent.auth import (
    authorize_analytics_delete,
    authorize_analytics_query,
    authorize_analytics_read,
    authorize_analytics_upload,
)
from app.agents.analytics_agent.cache import (
    DEFAULT_QUERY_CACHE,
    AnalyticsQueryCache,
    build_query_cache_key,
)
from app.agents.analytics_agent.ingestion import (
    delete_stored_dataset_file,
    ingest_dataset_bytes,
    load_dataset_dataframe,
    store_dataset_file,
)
from app.agents.analytics_agent.planner import AnalyticsLLMFn, plan_analytics_query
from app.agents.analytics_agent.profiling import (
    build_preview,
    build_sanitized_schema_for_llm,
    profile_dataframe,
)
from app.agents.analytics_agent.sandbox import run_in_sandbox
from app.agents.analytics_agent.schemas import (
    AnalyticsQueryResponse,
    AnalyticsQueryStatus,
    DatasetPreview,
    DatasetProfile,
    ExecutionMetadata,
    ProvenanceInfo,
    SandboxRequest,
)
from app.agents.sales_agent.auth import ActorContext
from app.core.config import Settings, get_settings
from app.core.security import record_audit_event
from app.database.analytics_repository import (
    create_dataset,
    create_query_record,
    get_dataset,
    get_query_record,
    soft_delete_dataset,
)
from app.database.models import AnalyticsDataset
from app.tools.analytics.validation import (
    AnalyticsLimits,
    DatasetValidationError,
    resolve_workspace_storage_path,
    sanitize_cell_for_export,
    sanitize_original_filename,
    validate_storage_key_file_type,
)

logger = logging.getLogger(__name__)

_MAX_STORED_RESULT_ROWS = 50
_SAFE_FILENAME_TOKEN_RE = re.compile(r"[^A-Za-z0-9_-]")


class DatasetNotFoundError(LookupError):
    """Raised when a dataset does not exist in the caller's workspace."""


class QueryNotFoundError(LookupError):
    """Raised when a query history record does not exist in the caller's workspace."""


def _effective_storage_dir(settings: Settings, storage_dir: Path | None) -> Path:
    if storage_dir is not None:
        return storage_dir.resolve()
    raw = Path(settings.analytics_storage_dir)
    if not raw.is_absolute():
        raw = (Path(__file__).resolve().parents[4] / raw).resolve()
    return raw


def _delete_orphan_file_logged(
    *,
    storage_dir: Path,
    workspace_id: str,
    storage_key: str,
    file_type: str,
    dataset_id: str | None = None,
    request_id: str | None = None,
) -> bool:
    try:
        delete_stored_dataset_file(storage_dir, workspace_id, storage_key, file_type)
        return True
    except Exception as exc:
        logger.warning(
            "analytics.dataset.orphan_cleanup_failed workspace=%s dataset_id=%s storage_key=%s file_type=%s error_type=%s request_id=%s",
            workspace_id,
            dataset_id or "-",
            storage_key,
            file_type,
            type(exc).__name__,
            request_id or "-",
        )
        return False


def verify_upload_commit_state(
    db: Session,
    *,
    workspace_id: str,
    dataset_id: str,
) -> Literal["committed", "absent", "unknown"]:
    """Inspect committed DB state on a fresh session after a failed commit.

    Returns ``"committed"`` if the row is durably present, ``"absent"`` if the
    DB is reachable and confirms the row was not committed, or ``"unknown"`` if
    commit outcome cannot be verified safely.
    """
    try:
        bind = db.get_bind()
        with Session(bind=bind) as check_session:
            found_id = check_session.execute(
                select(AnalyticsDataset.id).where(
                    AnalyticsDataset.id == dataset_id,
                    AnalyticsDataset.workspace_id == workspace_id,
                )
            ).scalar_one_or_none()
        return "committed" if found_id is not None else "absent"
    except Exception:
        return "unknown"


def cleanup_uncommitted_upload(
    db: Session,
    *,
    workspace_id: str,
    dataset_id: str,
    storage_key: str,
    file_type: str,
    settings: Settings | None = None,
    storage_dir: Path | None = None,
    request_id: str | None = None,
) -> Literal["deleted", "skipped_committed", "skipped_ambiguous", "cleanup_failed"]:
    """Remove an uploaded file ONLY when DB absence is positively verified."""
    commit_state = verify_upload_commit_state(
        db,
        workspace_id=workspace_id,
        dataset_id=dataset_id,
    )
    if commit_state == "committed":
        logger.warning(
            "analytics.dataset.upload_commit_ambiguous outcome=present workspace=%s dataset_id=%s storage_key=%s file_type=%s request_id=%s",
            workspace_id,
            dataset_id,
            storage_key,
            file_type,
            request_id or "-",
        )
        return "skipped_committed"
    if commit_state == "unknown":
        logger.warning(
            "analytics.dataset.upload_commit_ambiguous outcome=unknown workspace=%s dataset_id=%s storage_key=%s file_type=%s request_id=%s",
            workspace_id,
            dataset_id,
            storage_key,
            file_type,
            request_id or "-",
        )
        return "skipped_ambiguous"

    cfg = get_settings() if settings is None else settings
    target_dir = _effective_storage_dir(cfg, storage_dir)
    deleted = _delete_orphan_file_logged(
        storage_dir=target_dir,
        workspace_id=workspace_id,
        storage_key=storage_key,
        file_type=file_type,
        dataset_id=dataset_id,
        request_id=request_id,
    )
    return "deleted" if deleted else "cleanup_failed"


def upload_dataset(
    db: Session,
    *,
    actor: ActorContext,
    filename: str | None,
    content: bytes,
    sheet_name: str | None = None,
    settings: Settings | None = None,
    storage_dir: Path | None = None,
    request_id: str | None = None,
) -> AnalyticsDataset:
    """Authorize, validate, parse, profile, store, and flush an uploaded dataset.

    Callers that subsequently call ``db.commit()`` MUST call
    ``cleanup_uncommitted_upload(...)`` if commit raises ``SQLAlchemyError`` so
    orphaned files are removed only when rollback is confirmed.
    """
    ws = authorize_analytics_upload(actor, action="analytics.dataset.upload")
    cfg = get_settings() if settings is None else settings
    limits = AnalyticsLimits.from_settings(cfg)
    safe_name = sanitize_original_filename(filename)

    parsed = ingest_dataset_bytes(
        safe_name,
        content,
        sheet_name=sheet_name,
        limits=limits,
    )
    target_dir = _effective_storage_dir(cfg, storage_dir)
    storage_key, sha256 = store_dataset_file(target_dir, ws, parsed.file_type, content)

    try:
        record = create_dataset(
            db,
            workspace_id=ws,
            original_filename=safe_name,
            storage_key=storage_key,
            file_type=parsed.file_type,
            file_size_bytes=len(content),
            content_sha256=sha256,
            sheet_name=parsed.sheet_name,
            available_sheets=parsed.available_sheets,
            row_count=parsed.profile.row_count,
            column_count=parsed.profile.column_count,
            schema_json=build_sanitized_schema_for_llm(parsed.profile),
            profile_json=parsed.profile.model_dump(mode="json"),
            uploaded_by=actor.actor_id,
        )
    except Exception:
        # Flush failed before any commit was attempted: definitely uncommitted.
        _delete_orphan_file_logged(
            storage_dir=target_dir,
            workspace_id=ws,
            storage_key=storage_key,
            file_type=parsed.file_type,
            request_id=request_id,
        )
        raise

    logger.info(
        "analytics.dataset.uploaded workspace=%s dataset_id=%s file_type=%s rows=%d cols=%d request_id=%s",
        ws,
        record.id,
        record.file_type,
        record.row_count,
        record.column_count,
        request_id or "-",
    )
    return record


def get_dataset_profile(
    db: Session,
    *,
    actor: ActorContext,
    dataset_id: str,
    sheet_name: str | None = None,
    settings: Settings | None = None,
    storage_dir: Path | None = None,
) -> tuple[AnalyticsDataset, DatasetProfile]:
    """Return workspace-scoped dataset profile (re-profiling cleanly if sheet differs)."""
    ws = authorize_analytics_read(actor, action="analytics.dataset.profile")
    record = get_dataset(db, workspace_id=ws, dataset_id=dataset_id)
    if record is None:
        raise DatasetNotFoundError("Dataset not found.")

    if not sheet_name or sheet_name == record.sheet_name:
        return record, DatasetProfile.model_validate(record.profile_json)

    if record.file_type != "xlsx":
        raise DatasetValidationError(
            "Worksheet selection applies only to Excel (.xlsx) datasets.",
            code="invalid_sheet_selection",
        )
    cfg = get_settings() if settings is None else settings
    limits = AnalyticsLimits.from_settings(cfg)
    target_dir = _effective_storage_dir(cfg, storage_dir)
    validate_storage_key_file_type(record.storage_key, record.file_type)
    path = resolve_workspace_storage_path(target_dir, ws, record.storage_key)
    df, orig_map, selected_sheet, available_sheets, warnings = load_dataset_dataframe(
        path,
        "xlsx",
        sheet_name=sheet_name,
        limits=limits,
    )
    profile = profile_dataframe(
        df,
        original_column_map=orig_map,
        sheet_name=selected_sheet,
        available_sheets=available_sheets,
        warnings=warnings,
    )
    return record, profile


def get_dataset_preview(
    db: Session,
    *,
    actor: ActorContext,
    dataset_id: str,
    sheet_name: str | None = None,
    offset: int = 0,
    limit: int = 25,
    settings: Settings | None = None,
    storage_dir: Path | None = None,
) -> tuple[AnalyticsDataset, DatasetPreview]:
    ws = authorize_analytics_read(actor, action="analytics.dataset.preview")
    record = get_dataset(db, workspace_id=ws, dataset_id=dataset_id)
    if record is None:
        raise DatasetNotFoundError("Dataset not found.")

    cfg = get_settings() if settings is None else settings
    limits = AnalyticsLimits.from_settings(cfg)
    target_dir = _effective_storage_dir(cfg, storage_dir)
    validate_storage_key_file_type(record.storage_key, record.file_type)
    path = resolve_workspace_storage_path(target_dir, ws, record.storage_key)
    effective_sheet = sheet_name or record.sheet_name
    df, _orig, _selected, _sheets, _warnings = load_dataset_dataframe(
        path,
        record.file_type,  # type: ignore[arg-type]
        sheet_name=effective_sheet,
        limits=limits,
    )
    return record, build_preview(df, offset=offset, limit=limit)


def finalize_deleted_dataset_cleanup(
    *,
    workspace_id: str,
    dataset_id: str,
    storage_key: str,
    file_type: str,
    settings: Settings | None = None,
    storage_dir: Path | None = None,
    cache: AnalyticsQueryCache | None = None,
    db: Session | None = None,
    actor: ActorContext | None = None,
    request_id: str | None = None,
) -> bool:
    """Invalidate cache and delete physical file strictly AFTER soft-delete commit.

    If physical deletion fails, the dataset remains soft-deleted and inaccessible
    in the database, and structured logs plus a best-effort sanitized audit event
    record ``storage_key`` and ``dataset_id`` for safe retry/cleanup.
    """
    active_cache = cache or DEFAULT_QUERY_CACHE
    active_cache.invalidate_dataset(workspace_id=workspace_id, dataset_id=dataset_id)

    cfg = get_settings() if settings is None else settings
    target_dir = _effective_storage_dir(cfg, storage_dir)
    try:
        delete_stored_dataset_file(target_dir, workspace_id, storage_key, file_type)
        return True
    except Exception as exc:
        error_type = type(exc).__name__
        logger.warning(
            "analytics.dataset.file_cleanup_pending workspace=%s dataset_id=%s storage_key=%s file_type=%s error_type=%s request_id=%s",
            workspace_id,
            dataset_id,
            storage_key,
            file_type,
            error_type,
            request_id or "-",
        )
        if db is not None and actor is not None:
            record_audit_event(
                db,
                actor=actor,
                action="analytics.dataset.file_cleanup",
                resource_type="analytics_dataset",
                resource_id=dataset_id,
                outcome="pending",
                request_id=request_id,
                details={
                    "dataset_id": dataset_id,
                    "storage_key": storage_key,
                    "file_type": file_type,
                    "error_type": error_type,
                },
            )
            try:
                db.commit()
            except SQLAlchemyError:
                db.rollback()
        return False


def remove_dataset(
    db: Session,
    *,
    actor: ActorContext,
    dataset_id: str,
    settings: Settings | None = None,
    storage_dir: Path | None = None,
    cache: AnalyticsQueryCache | None = None,
    commit: bool = True,
    request_id: str | None = None,
) -> AnalyticsDataset:
    """Soft-delete a dataset safely without removing the file before DB commit.

    When ``commit=True`` (default), commits the soft deletion first and only
    then invalidates cache and deletes the physical file. When ``commit=False``,
    the caller owns committing the transaction and MUST subsequently call
    ``finalize_deleted_dataset_cleanup(...)`` after commit succeeds.
    """
    ws = authorize_analytics_delete(actor, action="analytics.dataset.delete")
    record = soft_delete_dataset(db, workspace_id=ws, dataset_id=dataset_id)
    if record is None:
        raise DatasetNotFoundError("Dataset not found.")

    if not commit:
        return record

    storage_key = record.storage_key
    file_type = record.file_type
    db.commit()
    finalize_deleted_dataset_cleanup(
        workspace_id=ws,
        dataset_id=record.id,
        storage_key=storage_key,
        file_type=file_type,
        settings=settings,
        storage_dir=storage_dir,
        cache=cache,
        db=db,
        actor=actor,
        request_id=request_id,
    )
    return record


def _build_bounded_payload_for_history(response: AnalyticsQueryResponse) -> dict[str, Any]:
    """Store bounded result data in DB history without bloating storage."""
    payload = response.model_dump(mode="json")
    if payload.get("table") and isinstance(payload["table"].get("rows"), list):
        payload["table"]["rows"] = payload["table"]["rows"][:_MAX_STORED_RESULT_ROWS]
    return payload


def run_dataset_query(
    db: Session,
    *,
    actor: ActorContext,
    dataset_id: str,
    question: str,
    sheet_name: str | None = None,
    table_page: int = 1,
    table_page_size: int = 25,
    bypass_cache: bool = False,
    llm_fn: AnalyticsLLMFn | None = None,
    settings: Settings | None = None,
    storage_dir: Path | None = None,
    cache: AnalyticsQueryCache | None = None,
    request_id: str | None = None,
) -> AnalyticsQueryResponse:
    """Plan, sandbox-execute, cache, persist, and return a natural-language query."""
    started = time.perf_counter()
    ws = authorize_analytics_query(actor, action="analytics.dataset.query")
    cfg = get_settings() if settings is None else settings
    limits = AnalyticsLimits.from_settings(cfg)
    active_cache = cache or DEFAULT_QUERY_CACHE

    record, profile = get_dataset_profile(
        db,
        actor=actor,
        dataset_id=dataset_id,
        sheet_name=sheet_name,
        settings=cfg,
        storage_dir=storage_dir,
    )
    effective_sheet = sheet_name or record.sheet_name
    cleaned_question = question.strip()

    planner_outcome = plan_analytics_query(
        cleaned_question,
        profile,
        llm_fn=llm_fn,
        model=cfg.analytics_model,
        request_id=request_id,
    )

    # Planner failure (LLM outage/unconfigured/invalid plan JSON)
    if not planner_outcome.ok or planner_outcome.plan is None:
        latency_ms = max(0, int((time.perf_counter() - started) * 1000))
        response = AnalyticsQueryResponse(
            dataset_id=record.id,
            question=cleaned_question,
            status="failed",
            summary=planner_outcome.error_message or "Unable to plan analytics query.",
            provenance=ProvenanceInfo(
                dataset_id=record.id,
                filename=record.original_filename,
                sheet_name=effective_sheet,
                content_sha256=record.content_sha256,
                rows_analyzed=profile.row_count,
            ),
            execution=ExecutionMetadata(
                sandbox_mode=cfg.analytics_sandbox_mode,
                model_used=planner_outcome.model_used,
                prompt_version=planner_outcome.prompt_version,
                latency_ms=latency_ms,
                confidence=0.0,
                diagnostic_code=planner_outcome.error_code,
            ),
            warnings=["No analytical values were fabricated."],
        )
        saved = create_query_record(
            db,
            workspace_id=ws,
            dataset_id=record.id,
            actor_id=actor.actor_id,
            question=cleaned_question,
            normalized_plan_json=None,
            cache_key=None,
            status="failed",
            summary=response.summary,
            result_meta_json={"error_code": planner_outcome.error_code},
            result_payload_json=_build_bounded_payload_for_history(response),
            model_used=planner_outcome.model_used,
            prompt_version=planner_outcome.prompt_version,
            latency_ms=latency_ms,
            error_code=planner_outcome.error_code,
            error_message=response.summary,
        )
        return response.model_copy(update={"query_id": saved.id, "created_at": saved.created_at})

    plan = planner_outcome.plan
    # Non-ready plan (clarification, unsupported, rejected_unsafe)
    if plan.intent_status != "ready":
        latency_ms = max(0, int((time.perf_counter() - started) * 1000))
        status_val: AnalyticsQueryStatus = plan.intent_status
        summary = (
            plan.clarification_question
            if status_val == "clarification_needed"
            else (plan.refusal_reason or "Request cannot be fulfilled.")
        )
        response = AnalyticsQueryResponse(
            dataset_id=record.id,
            question=cleaned_question,
            status=status_val,
            summary=summary or "Request requires clarification or cannot be executed.",
            clarification_question=plan.clarification_question,
            plan=plan,
            provenance=ProvenanceInfo(
                dataset_id=record.id,
                filename=record.original_filename,
                sheet_name=effective_sheet,
                content_sha256=record.content_sha256,
                rows_analyzed=profile.row_count,
            ),
            execution=ExecutionMetadata(
                sandbox_mode=cfg.analytics_sandbox_mode,
                model_used=planner_outcome.model_used,
                prompt_version=planner_outcome.prompt_version,
                latency_ms=latency_ms,
                confidence=plan.confidence,
                diagnostic_code=planner_outcome.error_code,
            ),
            handoff_required=planner_outcome.handoff_required,
            handoff_reason=planner_outcome.handoff_reason,
        )
        saved = create_query_record(
            db,
            workspace_id=ws,
            dataset_id=record.id,
            actor_id=actor.actor_id,
            question=cleaned_question,
            normalized_plan_json=plan.model_dump(mode="json"),
            cache_key=None,
            status=status_val,
            summary=response.summary,
            result_meta_json={"handoff_required": response.handoff_required},
            result_payload_json=_build_bounded_payload_for_history(response),
            model_used=planner_outcome.model_used,
            prompt_version=planner_outcome.prompt_version,
            latency_ms=latency_ms,
            error_code=status_val if status_val in {"unsupported", "rejected_unsafe"} else None,
            error_message=plan.refusal_reason if status_val in {"unsupported", "rejected_unsafe"} else None,
        )
        return response.model_copy(update={"query_id": saved.id, "created_at": saved.created_at})

    # Cache lookup scoped strictly by workspace, dataset ID, SHA-256, sheet, and plan.
    cache_key = build_query_cache_key(
        workspace_id=ws,
        dataset_id=record.id,
        content_sha256=record.content_sha256,
        sheet_name=effective_sheet,
        plan=plan,
        table_page=table_page,
        table_page_size=table_page_size,
        max_result_rows=limits.max_result_rows,
        max_chart_points=limits.max_chart_points,
    )
    cache_hit = False
    sbx_result = (
        None
        if bypass_cache
        else active_cache.get(cache_key, workspace_id=ws, dataset_id=record.id)
    )
    if sbx_result is not None:
        cache_hit = True
    else:
        target_dir = _effective_storage_dir(cfg, storage_dir)
        validate_storage_key_file_type(record.storage_key, record.file_type)
        dataset_path = resolve_workspace_storage_path(target_dir, ws, record.storage_key)
        sbx_req = SandboxRequest(
            dataset_path=str(dataset_path),
            file_type=record.file_type,  # type: ignore[arg-type]
            sheet_name=effective_sheet,
            plan=plan,
            table_page=table_page,
            table_page_size=table_page_size,
            max_rows=limits.max_rows,
            max_columns=limits.max_columns,
            max_cells=limits.max_cells,
            max_sheets=limits.max_sheets,
            max_zip_ratio=limits.max_zip_ratio,
            max_zip_uncompressed_bytes=limits.max_zip_uncompressed_bytes,
            max_result_rows=limits.max_result_rows,
            max_chart_points=limits.max_chart_points,
        )
        sbx_result = run_in_sandbox(
            sbx_req,
            mode=cfg.analytics_sandbox_mode,
            docker_image=cfg.analytics_sandbox_docker_image,
            timeout_seconds=limits.max_execution_seconds,
            memory_mb=limits.max_memory_mb,
            max_output_bytes=limits.max_output_bytes,
        )
        if sbx_result.ok:
            active_cache.set(cache_key, sbx_result, workspace_id=ws, dataset_id=record.id)

    latency_ms = max(0, int((time.perf_counter() - started) * 1000))
    if not sbx_result.ok:
        logger.warning(
            "analytics.sandbox.failed error_code=%s dataset_id=%s request_id=%s",
            sbx_result.error_code,
            record.id,
            request_id or "-",
        )
        response = AnalyticsQueryResponse(
            dataset_id=record.id,
            question=cleaned_question,
            status="failed",
            summary=sbx_result.error_message or "Analytics execution failed safely.",
            plan=plan,
            provenance=ProvenanceInfo(
                dataset_id=record.id,
                filename=record.original_filename,
                sheet_name=effective_sheet,
                content_sha256=record.content_sha256,
                rows_analyzed=profile.row_count,
                operation=plan.operation,
            ),
            execution=ExecutionMetadata(
                sandbox_mode=cfg.analytics_sandbox_mode,
                model_used=planner_outcome.model_used,
                prompt_version=planner_outcome.prompt_version,
                latency_ms=latency_ms,
                execution_ms=sbx_result.execution_ms,
                cache_hit=cache_hit,
                confidence=plan.confidence,
                diagnostic_code="sandbox_execution_failed",
            ),
        )
        saved = create_query_record(
            db,
            workspace_id=ws,
            dataset_id=record.id,
            actor_id=actor.actor_id,
            question=cleaned_question,
            normalized_plan_json=plan.model_dump(mode="json"),
            cache_key=cache_key,
            status="failed",
            summary=response.summary,
            result_meta_json={
                "error_code": "sandbox_execution_failed",
                "sandbox_error_code": sbx_result.error_code,
            },
            result_payload_json=_build_bounded_payload_for_history(response),
            model_used=planner_outcome.model_used,
            prompt_version=planner_outcome.prompt_version,
            latency_ms=latency_ms,
            error_code="sandbox_execution_failed",
            error_message=response.summary,
        )
        return response.model_copy(update={"query_id": saved.id, "created_at": saved.created_at})

    result_row_count = sbx_result.table.total_rows if sbx_result.table else 0
    truncated = bool(
        (sbx_result.table and sbx_result.table.truncated)
        or (sbx_result.chart and sbx_result.chart.truncated)
    )
    response = AnalyticsQueryResponse(
        dataset_id=record.id,
        question=cleaned_question,
        status="success",
        summary=sbx_result.summary,
        plan=plan,
        kpis=sbx_result.kpis,
        table=sbx_result.table,
        chart=sbx_result.chart,
        metrics=sbx_result.metrics,
        provenance=ProvenanceInfo(
            dataset_id=record.id,
            filename=record.original_filename,
            sheet_name=effective_sheet,
            content_sha256=record.content_sha256,
            columns_used=sbx_result.columns_used,
            rows_analyzed=sbx_result.rows_analyzed,
            rows_after_filter=sbx_result.rows_after_filter,
            operation=plan.operation,
        ),
        execution=ExecutionMetadata(
            sandbox_mode=cfg.analytics_sandbox_mode,
            model_used=planner_outcome.model_used,
            prompt_version=planner_outcome.prompt_version,
            latency_ms=latency_ms,
            execution_ms=sbx_result.execution_ms,
            cache_hit=cache_hit,
            result_row_count=result_row_count,
            truncated=truncated,
            confidence=plan.confidence,
        ),
        warnings=sbx_result.warnings,
        handoff_required=planner_outcome.handoff_required,
        handoff_reason=planner_outcome.handoff_reason,
    )
    meta = {
        "operation": plan.operation,
        "columns_used": sbx_result.columns_used,
        "result_row_count": result_row_count,
        "chart_type": sbx_result.chart.chart_type if sbx_result.chart else "none",
        "cache_hit": cache_hit,
        "warning_count": len(sbx_result.warnings),
    }
    saved = create_query_record(
        db,
        workspace_id=ws,
        dataset_id=record.id,
        actor_id=actor.actor_id,
        question=cleaned_question,
        normalized_plan_json=plan.model_dump(mode="json"),
        cache_key=cache_key,
        status="success",
        summary=response.summary,
        result_meta_json=meta,
        result_payload_json=_build_bounded_payload_for_history(response),
        model_used=planner_outcome.model_used,
        prompt_version=planner_outcome.prompt_version,
        latency_ms=latency_ms,
        error_code=None,
        error_message=None,
    )
    logger.info(
        "analytics.query.executed workspace=%s dataset_id=%s query_id=%s op=%s status=success cache_hit=%s latency_ms=%d",
        ws,
        record.id,
        saved.id,
        plan.operation,
        cache_hit,
        latency_ms,
    )
    return response.model_copy(update={"query_id": saved.id, "created_at": saved.created_at})


def export_query_result_csv(
    db: Session,
    *,
    actor: ActorContext,
    dataset_id: str,
    query_id: str,
) -> tuple[str, str]:
    """Export stored query result table as formula-injection-sanitized CSV."""
    ws = authorize_analytics_read(actor, action="analytics.query.export")
    dataset = get_dataset(db, workspace_id=ws, dataset_id=dataset_id, include_deleted=False)
    if dataset is None:
        raise DatasetNotFoundError("Dataset not found.")

    record = get_query_record(db, workspace_id=ws, dataset_id=dataset_id, query_id=query_id)
    if record is None or record.workspace_id != ws or record.dataset_id != dataset.id:
        raise QueryNotFoundError("Query record not found.")

    payload = record.result_payload_json if isinstance(record.result_payload_json, dict) else {}
    table = payload.get("table")
    if not isinstance(table, dict):
        raise DatasetValidationError(
            "This query does not contain an exportable table.",
            code="no_export_table",
        )
    columns = table.get("columns")
    rows = table.get("rows")
    if not isinstance(columns, list) or not columns:
        raise DatasetValidationError("Query table is empty.", code="no_export_table")
    if not isinstance(rows, list):
        raise DatasetValidationError(
            "Query table rows are invalid.",
            code="no_export_table",
        )

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([sanitize_cell_for_export(c) for c in columns])
    for row in rows:
        if not isinstance(row, dict):
            continue
        writer.writerow([sanitize_cell_for_export(row.get(c)) for c in columns])

    safe_prefix = _SAFE_FILENAME_TOKEN_RE.sub("", query_id[:8]) or "export"
    filename = f"analytics_result_{safe_prefix}.csv"
    return filename, buf.getvalue()
