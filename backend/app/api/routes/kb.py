"""Admin-only Support RAG Knowledge Base PDF management (``/api/v1/admin/kb``)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status
from sqlalchemy.orm import Session

from app.api.dependencies import get_runtime_settings
from app.api.routes.admin_qa import require_admin_principal
from app.core.auth import VerifiedPrincipal
from app.core.config import Settings
from app.database.session import get_db
from app.services.kb_service import (
    KBValidationError,
    delete_knowledge_document,
    list_knowledge_documents,
    upload_and_index_pdf,
)

router = APIRouter(prefix="/api/v1/admin/kb", tags=["admin-kb"])


@router.get("/documents")
def list_documents(
    principal: VerifiedPrincipal = Depends(require_admin_principal),
    db: Session = Depends(get_db),
) -> dict:
    return {"items": list_knowledge_documents(db, workspace_id=principal.workspace_id)}


@router.post("/documents", status_code=status.HTTP_201_CREATED)
async def upload_document(
    file: UploadFile = File(...),
    principal: VerifiedPrincipal = Depends(require_admin_principal),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_runtime_settings),
) -> dict:
    max_bytes = settings.kb_max_upload_size_mb * 1024 * 1024
    raw_bytes = await file.read(max_bytes + 1)
    try:
        record = upload_and_index_pdf(
            db,
            workspace_id=principal.workspace_id,
            actor_id=principal.user_id,
            original_filename=file.filename or "document.pdf",
            raw_bytes=raw_bytes,
            settings=settings,
        )
    except KBValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from None
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Failed to index PDF document into Knowledge Base.",
        ) from None
    return {
        "id": record.id,
        "filename": record.filename,
        "file_size_bytes": record.file_size_bytes,
        "page_count": record.page_count,
        "chunk_count": record.chunk_count,
        "is_bundled": record.is_bundled,
        "status": record.status,
        "uploaded_by": record.uploaded_by,
        "created_at": record.created_at.isoformat() if record.created_at else None,
    }


@router.delete("/documents/{doc_id}")
def delete_document(
    doc_id: str,
    principal: VerifiedPrincipal = Depends(require_admin_principal),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_runtime_settings),
) -> dict:
    try:
        delete_knowledge_document(
            db,
            workspace_id=principal.workspace_id,
            doc_id=doc_id,
            settings=settings,
        )
    except KBValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from None
    except FileNotFoundError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Knowledge base document not found.",
        ) from None
    return {"deleted": True, "id": doc_id}
