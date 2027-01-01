"""Support RAG retriever supporting both full ChromaDB and low-RAM lite BM25 mode."""

from __future__ import annotations

import importlib.util
import logging
import os
import sqlite3
import threading
from pathlib import Path
from typing import Any

from app.agents.support_agent.src.lite_retriever import (
    lite_chunk_count,
    lite_delete_chunks,
    lite_retrieve_documents,
    lite_upsert_chunks,
    reset_lite_cache,
)

logger = logging.getLogger(__name__)

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "Data"
CHROMA_DIR = BASE_DIR / "chroma_db"

COLLECTION_NAME = "novatech_support"
EMBEDDING_MODEL = "sentence-transformers/all-MiniLM-L6-v2"

_init_lock = threading.Lock()
_collection: Any = None


def _resolve_retrieval_mode() -> str:
    """Resolve ``chroma`` vs ``lite`` without importing PyTorch or ChromaDB."""
    raw = os.environ.get("SUPPORT_RETRIEVAL_MODE", "").strip().lower()
    if not raw:
        try:
            from app.core.config import get_settings

            raw = get_settings().support_retrieval_mode
        except Exception:
            raw = "auto"

    if raw == "lite":
        return "lite"
    if raw == "chroma":
        return "chroma"
    has_chroma = importlib.util.find_spec("chromadb") is not None
    has_st = importlib.util.find_spec("sentence_transformers") is not None
    return "chroma" if (has_chroma and has_st) else "lite"


def _get_collection() -> Any:
    """Lazily initialize ChromaDB and sentence-transformer embeddings."""
    global _collection
    if _collection is not None:
        return _collection

    with _init_lock:
        if _collection is not None:
            return _collection

        if not CHROMA_DIR.is_dir():
            logger.warning("Support ChromaDB directory missing at %s", CHROMA_DIR)
            return None

        import chromadb
        from chromadb.utils.embedding_functions import (
            SentenceTransformerEmbeddingFunction,
        )

        embedding_function = SentenceTransformerEmbeddingFunction(
            model_name=EMBEDDING_MODEL
        )
        client = chromadb.PersistentClient(path=str(CHROMA_DIR))
        try:
            _collection = client.get_collection(
                name=COLLECTION_NAME,
                embedding_function=embedding_function,
            )
        except Exception as exc:
            logger.warning(
                "Support ChromaDB collection unavailable error_type=%s",
                type(exc).__name__,
            )
            return None
        return _collection


def reset_retriever_cache() -> None:
    """Reset cached ChromaDB and lite retriever state (primarily for tests)."""
    global _collection
    with _init_lock:
        _collection = None
    reset_lite_cache()


def upsert_document_chunks(
    *,
    ids: list[str],
    documents: list[str],
    metadatas: list[dict[str, Any]],
) -> int:
    """Upsert chunk embeddings (or lite BM25 records) into Support KB storage."""
    if not ids:
        return 0
    if _resolve_retrieval_mode() == "lite":
        return lite_upsert_chunks(ids=ids, documents=documents, metadatas=metadatas)

    collection = _get_collection()
    if collection is None:
        raise RuntimeError("Support ChromaDB collection is unavailable.")
    batch_size = 100
    for start in range(0, len(documents), batch_size):
        end = start + batch_size
        collection.upsert(
            ids=ids[start:end],
            documents=documents[start:end],
            metadatas=metadatas[start:end],
        )
    return len(documents)


def delete_document_chunks(*, doc_id: str) -> None:
    """Delete all chunks belonging to an uploaded KnowledgeDocument ID."""
    if _resolve_retrieval_mode() == "lite":
        lite_delete_chunks(doc_id=doc_id)
        return

    collection = _get_collection()
    if collection is None:
        return
    collection.delete(where={"doc_id": doc_id})


def get_knowledge_base_status() -> dict[str, Any]:
    """Inspect Support PDFs and index without loading PyTorch or embeddings."""
    mode = _resolve_retrieval_mode()
    pdf_files = (
        sorted(p.name for p in DATA_DIR.glob("*.pdf") if p.is_file())
        if DATA_DIR.is_dir()
        else []
    )
    sqlite_path = CHROMA_DIR / "chroma.sqlite3"
    chroma_exists = sqlite_path.is_file()
    sqlite_size_bytes = sqlite_path.stat().st_size if chroma_exists else 0
    chunk_count: int | None = None

    if mode == "lite":
        chunk_count = lite_chunk_count(CHROMA_DIR, DATA_DIR)
    elif chroma_exists:
        try:
            uri = f"file:{sqlite_path}?mode=ro"
            with sqlite3.connect(uri, uri=True, timeout=2.0) as conn:
                row = conn.execute("SELECT COUNT(*) FROM embeddings").fetchone()
                if row is not None:
                    chunk_count = int(row[0])
        except sqlite3.Error:
            chunk_count = None

    return {
        "collection_name": COLLECTION_NAME,
        "retrieval_mode": mode,
        "embedding_model": "lite-bm25" if mode == "lite" else EMBEDDING_MODEL,
        "documents_present": len(pdf_files),
        "document_names": pdf_files,
        "index_present": chroma_exists or (mode == "lite" and (chunk_count or 0) > 0),
        "index_size_bytes": sqlite_size_bytes,
        "chunk_count": chunk_count,
    }


def retrieve_documents(query: str, top_k: int = 5) -> list:
    if not query.strip():
        raise ValueError("Query cannot be empty.")

    if _resolve_retrieval_mode() == "lite":
        return lite_retrieve_documents(
            query,
            top_k=top_k,
            chroma_dir=CHROMA_DIR,
            data_dir=DATA_DIR,
        )

    collection = _get_collection()
    if collection is None:
        return []

    count = collection.count()
    if count == 0:
        return []

    results = collection.query(
        query_texts=[query],
        n_results=min(top_k, count),
        include=["documents", "metadatas", "distances"],
    )

    retrieved_documents = []

    for chunk_id, document, metadata, distance in zip(
        results["ids"][0],
        results["documents"][0],
        results["metadatas"][0],
        results["distances"][0],
    ):
        retrieved_documents.append(
            {
                "chunk_id": chunk_id,
                "content": document,
                "source": metadata["source"],
                "page": metadata["page"],
                "distance": distance,
            }
        )

    return retrieved_documents


if __name__ == "__main__":
    user_query = input("Enter customer query: ")

    results = retrieve_documents(user_query)

    for index, result in enumerate(results, start=1):
        print(f"\nResult {index}")
        print(f"Source: {result['source']}")
        print(f"Page: {result['page']}")
        print(f"Distance: {result['distance']:.4f}")
        print(f"Content: {result['content']}")
