"""Support RAG ChromaDB retriever with lazy initialization and status checks."""

from __future__ import annotations

import logging
import sqlite3
import threading
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "Data"
CHROMA_DIR = BASE_DIR / "chroma_db"

COLLECTION_NAME = "novatech_support"
EMBEDDING_MODEL = "sentence-transformers/all-MiniLM-L6-v2"

_init_lock = threading.Lock()
_collection: Any = None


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
    """Reset the cached ChromaDB collection handle (primarily for tests)."""
    global _collection
    with _init_lock:
        _collection = None


def upsert_document_chunks(
    *,
    ids: list[str],
    documents: list[str],
    metadatas: list[dict[str, Any]],
) -> int:
    """Upsert chunk embeddings into the shared Support ChromaDB collection."""
    if not ids:
        return 0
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
    """Delete all ChromaDB chunks belonging to an uploaded KnowledgeDocument ID."""
    collection = _get_collection()
    if collection is None:
        return
    collection.delete(where={"doc_id": doc_id})


def get_knowledge_base_status() -> dict[str, Any]:
    """Inspect Support PDFs and local ChromaDB index without loading embeddings."""
    pdf_files = (
        sorted(p.name for p in DATA_DIR.glob("*.pdf") if p.is_file())
        if DATA_DIR.is_dir()
        else []
    )
    sqlite_path = CHROMA_DIR / "chroma.sqlite3"
    chroma_exists = sqlite_path.is_file()
    sqlite_size_bytes = sqlite_path.stat().st_size if chroma_exists else 0
    chunk_count: int | None = None

    if chroma_exists:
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
        "embedding_model": EMBEDDING_MODEL,
        "documents_present": len(pdf_files),
        "document_names": pdf_files,
        "index_present": chroma_exists,
        "index_size_bytes": sqlite_size_bytes,
        "chunk_count": chunk_count,
    }


def retrieve_documents(query: str, top_k: int = 5) -> list:
    if not query.strip():
        raise ValueError("Query cannot be empty.")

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
