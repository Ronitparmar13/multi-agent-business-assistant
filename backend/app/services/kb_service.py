"""Admin-managed Support RAG Knowledge Base PDF ingestion and lifecycle."""

from __future__ import annotations

import hashlib
import re
import uuid
from pathlib import Path
from typing import Any

import pymupdf
from langchain_text_splitters import RecursiveCharacterTextSplitter
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agents.support_agent.src.retriever import (
    DATA_DIR,
    delete_document_chunks,
    upsert_document_chunks,
)
from app.core.config import Settings
from app.database.models import KnowledgeDocStatus, KnowledgeDocument

_FILENAME_SAFE_RE = re.compile(r"[^A-Za-z0-9._-]+")
_SPLITTER = RecursiveCharacterTextSplitter(chunk_size=800, chunk_overlap=150)


class KBValidationError(ValueError):
    """Raised when an uploaded Knowledge Base PDF fails validation."""


def _sanitize_filename(raw: str) -> str:
    name = Path(raw or "document.pdf").name
    cleaned = _FILENAME_SAFE_RE.sub("_", name).strip("._") or "document.pdf"
    if not cleaned.lower().endswith(".pdf"):
        cleaned = f"{cleaned}.pdf"
    return cleaned[:200]


def _workspace_kb_dir(base_dir: Path, workspace_id: str) -> Path:
    ws_hash = hashlib.sha256(workspace_id.encode("utf-8")).hexdigest()[:24]
    target = (base_dir / ws_hash).resolve()
    base_resolved = base_dir.resolve()
    if target.parent != base_resolved:
        raise KBValidationError("Invalid storage path.")
    target.mkdir(parents=True, exist_ok=True)
    return target


def _extract_pdf_pages(raw_bytes: bytes) -> list[dict[str, Any]]:
    pages: list[dict[str, Any]] = []
    with pymupdf.open(stream=raw_bytes, filetype="pdf") as pdf:
        if pdf.is_encrypted:
            raise KBValidationError("Encrypted PDFs are not supported.")
        for page_number, page in enumerate(pdf, start=1):
            text = re.sub(r"\s+", " ", page.get_text("text")).strip()
            if text:
                pages.append({"page": page_number, "text": text})
    return pages


def list_knowledge_documents(db: Session, *, workspace_id: str) -> list[dict[str, Any]]:
    """Return the bundled NovaTech baseline PDFs plus active uploaded documents."""
    items: list[dict[str, Any]] = []
    if DATA_DIR.is_dir():
        for pdf_path in sorted(DATA_DIR.glob("*.pdf")):
            if pdf_path.is_file():
                items.append(
                    {
                        "id": f"bundled:{pdf_path.stem}",
                        "filename": pdf_path.name,
                        "file_size_bytes": pdf_path.stat().st_size,
                        "page_count": None,
                        "chunk_count": None,
                        "is_bundled": True,
                        "status": "ready",
                        "uploaded_by": "system",
                        "created_at": None,
                    }
                )

    uploaded = db.execute(
        select(KnowledgeDocument)
        .where(
            KnowledgeDocument.workspace_id == workspace_id,
            KnowledgeDocument.status == KnowledgeDocStatus.READY.value,
        )
        .order_by(KnowledgeDocument.created_at.desc())
    ).scalars().all()
    for doc in uploaded:
        items.append(
            {
                "id": doc.id,
                "filename": doc.filename,
                "file_size_bytes": doc.file_size_bytes,
                "page_count": doc.page_count,
                "chunk_count": doc.chunk_count,
                "is_bundled": doc.is_bundled,
                "status": doc.status,
                "uploaded_by": doc.uploaded_by,
                "created_at": doc.created_at.isoformat() if doc.created_at else None,
            }
        )
    return items


def upload_and_index_pdf(
    db: Session,
    *,
    workspace_id: str,
    actor_id: str,
    original_filename: str,
    raw_bytes: bytes,
    settings: Settings,
    index_fn=upsert_document_chunks,
) -> KnowledgeDocument:
    """Validate, store, chunk, embed, and persist an uploaded PDF document."""
    max_bytes = settings.kb_max_upload_size_mb * 1024 * 1024
    if not raw_bytes:
        raise KBValidationError("Uploaded PDF file is empty.")
    if len(raw_bytes) > max_bytes:
        raise KBValidationError(
            f"PDF exceeds maximum allowed size ({settings.kb_max_upload_size_mb} MB)."
        )
    if not raw_bytes.startswith(b"%PDF-"):
        raise KBValidationError("Invalid file format. Only valid PDF files are accepted.")

    try:
        pages = _extract_pdf_pages(raw_bytes)
    except KBValidationError:
        raise
    except Exception:
        raise KBValidationError("Unable to parse PDF contents.") from None

    if not pages:
        raise KBValidationError(
            "No extractable text found in PDF (scanned image-only PDFs require OCR)."
        )

    doc_id = str(uuid.uuid4())
    safe_name = _sanitize_filename(original_filename)
    storage_key = f"{uuid.uuid4().hex}.pdf"
    content_sha = hashlib.sha256(raw_bytes).hexdigest()

    ids: list[str] = []
    documents: list[str] = []
    metadatas: list[dict[str, Any]] = []
    for page_item in pages:
        for chunk_index, chunk in enumerate(_SPLITTER.split_text(page_item["text"])):
            ids.append(f"kb_{doc_id}_p{page_item['page']}_c{chunk_index}")
            documents.append(chunk)
            metadatas.append(
                {
                    "source": safe_name,
                    "page": page_item["page"],
                    "chunk_index": chunk_index,
                    "doc_id": doc_id,
                    "workspace_id": workspace_id,
                }
            )

    ws_dir = _workspace_kb_dir(Path(settings.kb_storage_dir), workspace_id)
    target_path = ws_dir / storage_key
    target_path.write_bytes(raw_bytes)

    try:
        chunk_count = index_fn(ids=ids, documents=documents, metadatas=metadatas)
        record = KnowledgeDocument(
            id=doc_id,
            workspace_id=workspace_id,
            filename=safe_name,
            storage_key=storage_key,
            content_sha256=content_sha,
            file_size_bytes=len(raw_bytes),
            page_count=len(pages),
            chunk_count=chunk_count,
            is_bundled=False,
            status=KnowledgeDocStatus.READY.value,
            uploaded_by=actor_id[:128],
        )
        db.add(record)
        db.commit()
        db.refresh(record)
        return record
    except Exception:
        db.rollback()
        try:
            target_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def delete_knowledge_document(
    db: Session,
    *,
    workspace_id: str,
    doc_id: str,
    settings: Settings,
    delete_chunks_fn=delete_document_chunks,
) -> None:
    if doc_id.startswith("bundled:"):
        raise KBValidationError("Bundled baseline documents cannot be deleted.")
    record = db.execute(
        select(KnowledgeDocument).where(
            KnowledgeDocument.id == doc_id,
            KnowledgeDocument.workspace_id == workspace_id,
            KnowledgeDocument.status == KnowledgeDocStatus.READY.value,
        )
    ).scalar_one_or_none()
    if record is None:
        raise FileNotFoundError("Knowledge base document not found.")

    record.status = KnowledgeDocStatus.DELETED.value
    db.commit()

    try:
        delete_chunks_fn(doc_id=record.id)
    except Exception:
        pass

    ws_dir = _workspace_kb_dir(Path(settings.kb_storage_dir), workspace_id)
    target_path = (ws_dir / record.storage_key).resolve()
    if target_path.parent == ws_dir and target_path.is_file():
        target_path.unlink(missing_ok=True)
