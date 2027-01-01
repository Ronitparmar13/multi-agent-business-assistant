"""Zero-PyTorch, low-RAM Okapi BM25 Support RAG retriever for 512 MB cloud tiers.

Reads the bundled NovaTech chunks directly from ``chroma.sqlite3`` using Python's
stdlib ``sqlite3`` (read-only) so no ``torch``, ``sentence-transformers``, or
``chromadb`` packages are needed at runtime. Admin-uploaded PDF chunks are
persisted atomically in ``<kb_storage_dir>/lite_chunks.json``.
"""

from __future__ import annotations

import json
import logging
import math
import os
import re
import sqlite3
import tempfile
import threading
from collections import Counter
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_TOKEN_RE = re.compile(r"[a-z0-9]+")
_STOPWORDS = frozenset(
    {
        "a", "an", "and", "are", "as", "at", "be", "by", "can", "do", "does",
        "for", "from", "have", "how", "i", "in", "is", "it", "me", "my", "of",
        "on", "or", "our", "please", "tell", "that", "the", "their", "this",
        "to", "us", "was", "we", "what", "when", "where", "which", "who", "will",
        "with", "would", "you", "your",
    }
)
_SUFFIXES = ("ations", "ation", "ments", "ment", "ings", "ing", "ies", "ers", "ed", "es", "s")

_lock = threading.Lock()
_bundled_cache: list[dict[str, Any]] | None = None
_uploaded_cache: list[dict[str, Any]] | None = None
_uploaded_cache_path: Path | None = None


def _stem(token: str) -> str:
    if len(token) <= 3:
        return token
    for suffix in _SUFFIXES:
        if token.endswith(suffix) and len(token) - len(suffix) >= 3:
            if suffix == "ies":
                return token[:-3] + "y"
            return token[: -len(suffix)]
    return token


def _tokenize(text: str) -> list[str]:
    tokens: list[str] = []
    for raw in _TOKEN_RE.findall(text.lower()):
        if raw in _STOPWORDS:
            continue
        stemmed = _stem(raw)
        if stemmed and stemmed not in _STOPWORDS:
            tokens.append(stemmed)
    return tokens


def _get_store_path() -> Path:
    from app.core.config import get_settings

    base = Path(get_settings().kb_storage_dir)
    base.mkdir(parents=True, exist_ok=True)
    return base / "lite_chunks.json"


def _load_bundled_chunks(chroma_dir: Path, data_dir: Path) -> list[dict[str, Any]]:
    global _bundled_cache
    if _bundled_cache is not None:
        return _bundled_cache

    sqlite_path = chroma_dir / "chroma.sqlite3"
    chunks: list[dict[str, Any]] = []
    if sqlite_path.is_file():
        try:
            uri = f"file:{sqlite_path}?mode=ro"
            with sqlite3.connect(uri, uri=True, timeout=3.0) as conn:
                rows = conn.execute(
                    """
                    SELECT
                        e.embedding_id,
                        m_doc.string_value AS content,
                        m_src.string_value AS source,
                        m_pg.int_value AS page
                    FROM embeddings e
                    JOIN embedding_metadata m_doc
                        ON m_doc.id = e.id AND m_doc.key = 'chroma:document'
                    JOIN embedding_metadata m_src
                        ON m_src.id = e.id AND m_src.key = 'source'
                    LEFT JOIN embedding_metadata m_pg
                        ON m_pg.id = e.id AND m_pg.key = 'page'
                    WHERE m_doc.string_value IS NOT NULL
                    ORDER BY e.id ASC
                    """
                ).fetchall()
            for chunk_id, content, source, page in rows:
                chunks.append(
                    {
                        "chunk_id": str(chunk_id),
                        "content": str(content),
                        "source": str(source),
                        "page": int(page) if page is not None else 1,
                        "doc_id": None,
                    }
                )
        except sqlite3.Error as exc:
            logger.warning("Lite retriever SQLite read failed error_type=%s", type(exc).__name__)

    if not chunks and data_dir.is_dir():
        try:
            import pymupdf

            for pdf_path in sorted(data_dir.glob("*.pdf")):
                with pymupdf.open(pdf_path) as pdf:
                    for page_num, page in enumerate(pdf, start=1):
                        text = re.sub(r"\s+", " ", page.get_text("text")).strip()
                        if text:
                            chunks.append(
                                {
                                    "chunk_id": f"{pdf_path.stem}_p{page_num}",
                                    "content": text,
                                    "source": pdf_path.name,
                                    "page": page_num,
                                    "doc_id": None,
                                }
                            )
        except Exception as exc:
            logger.warning("Lite retriever PDF fallback failed error_type=%s", type(exc).__name__)

    _bundled_cache = chunks
    return chunks


def _load_uploaded_chunks() -> list[dict[str, Any]]:
    global _uploaded_cache, _uploaded_cache_path
    path = _get_store_path()
    if _uploaded_cache is not None and _uploaded_cache_path == path:
        return _uploaded_cache

    data: list[dict[str, Any]] = []
    if path.is_file():
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(loaded, list):
                data = [item for item in loaded if isinstance(item, dict)]
        except (OSError, json.JSONDecodeError):
            data = []
    _uploaded_cache = data
    _uploaded_cache_path = path
    return data


def _save_uploaded_chunks(chunks: list[dict[str, Any]]) -> None:
    global _uploaded_cache, _uploaded_cache_path
    path = _get_store_path()
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix="lite_chunks_", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(chunks, handle, ensure_ascii=False)
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    _uploaded_cache = chunks
    _uploaded_cache_path = path


def reset_lite_cache() -> None:
    global _bundled_cache, _uploaded_cache, _uploaded_cache_path
    with _lock:
        _bundled_cache = None
        _uploaded_cache = None
        _uploaded_cache_path = None


def lite_upsert_chunks(
    *,
    ids: list[str],
    documents: list[str],
    metadatas: list[dict[str, Any]],
) -> int:
    if not ids:
        return 0
    with _lock:
        existing = [dict(item) for item in _load_uploaded_chunks()]
        id_set = set(ids)
        kept = [item for item in existing if item.get("chunk_id") not in id_set]
        for chunk_id, doc, meta in zip(ids, documents, metadatas):
            kept.append(
                {
                    "chunk_id": str(chunk_id),
                    "content": str(doc),
                    "source": str(meta.get("source", "uploaded.pdf")),
                    "page": int(meta.get("page", 1) or 1),
                    "doc_id": meta.get("doc_id"),
                }
            )
        _save_uploaded_chunks(kept)
    return len(documents)


def lite_delete_chunks(*, doc_id: str) -> None:
    with _lock:
        existing = _load_uploaded_chunks()
        kept = [item for item in existing if item.get("doc_id") != doc_id]
        if len(kept) != len(existing):
            _save_uploaded_chunks(kept)


def lite_chunk_count(chroma_dir: Path, data_dir: Path) -> int:
    with _lock:
        return len(_load_bundled_chunks(chroma_dir, data_dir)) + len(_load_uploaded_chunks())


def lite_retrieve_documents(
    query: str,
    *,
    top_k: int,
    chroma_dir: Path,
    data_dir: Path,
) -> list[dict[str, Any]]:
    query_tokens = _tokenize(query)
    if not query_tokens:
        return []

    with _lock:
        corpus = list(_load_bundled_chunks(chroma_dir, data_dir)) + list(_load_uploaded_chunks())
    if not corpus:
        return []

    doc_tokens = [_tokenize(f"{item['source']} {item['content']}") for item in corpus]
    doc_freqs: Counter[str] = Counter()
    for tokens in doc_tokens:
        for term in set(tokens):
            doc_freqs[term] += 1

    n_docs = len(corpus)
    avgdl = sum(len(t) for t in doc_tokens) / max(1, n_docs)
    k1 = 1.5
    b = 0.75
    query_counts = Counter(query_tokens)

    scored: list[tuple[float, dict[str, Any]]] = []
    for item, tokens in zip(corpus, doc_tokens):
        if not tokens:
            continue
        tf = Counter(tokens)
        dl = len(tokens)
        score = 0.0
        for term, qf in query_counts.items():
            df = doc_freqs.get(term, 0)
            if df == 0:
                continue
            freq = tf.get(term, 0)
            if freq == 0:
                continue
            idf = math.log(1.0 + (n_docs - df + 0.5) / (df + 0.5))
            denom = freq + k1 * (1.0 - b + b * (dl / max(1.0, avgdl)))
            score += idf * ((freq * (k1 + 1.0)) / denom) * (1.0 + 0.1 * (qf - 1))
        if score > 0.0:
            scored.append((score, item))

    scored.sort(key=lambda pair: pair[0], reverse=True)
    results: list[dict[str, Any]] = []
    for score, item in scored[:top_k]:
        results.append(
            {
                "chunk_id": item["chunk_id"],
                "content": item["content"],
                "source": item["source"],
                "page": item["page"],
                "distance": round(1.0 / (1.0 + score), 4),
            }
        )
    return results
