"""Unit tests for the zero-PyTorch lite BM25 Support RAG retriever & config helpers."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.agents.support_agent.src import retriever
from app.core.config import Settings, clear_settings_cache


@pytest.fixture
def lite_kb_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    monkeypatch.setenv("SUPPORT_RETRIEVAL_MODE", "lite")
    monkeypatch.setenv("KB_STORAGE_DIR", str(tmp_path / "kb"))
    clear_settings_cache()
    retriever.reset_retriever_cache()
    yield tmp_path / "kb"
    monkeypatch.delenv("SUPPORT_RETRIEVAL_MODE", raising=False)
    monkeypatch.delenv("KB_STORAGE_DIR", raising=False)
    clear_settings_cache()
    retriever.reset_retriever_cache()


def test_settings_normalizes_neon_and_postgres_urls() -> None:
    s1 = Settings(_env_file=None, database_url="postgres://user:pass@ep-demo.neon.tech/neondb?sslmode=require")
    s2 = Settings(_env_file=None, database_url="postgresql://user:pass@ep-demo.neon.tech/neondb?sslmode=require")
    assert s1.database_url.startswith("postgresql+psycopg://user:pass@ep-demo.neon.tech/")
    assert s2.database_url.startswith("postgresql+psycopg://user:pass@ep-demo.neon.tech/")
    assert Settings(_env_file=None, oauth_cookie_samesite="none").oauth_cookie_samesite == "none"
    assert Settings(_env_file=None, support_retrieval_mode="lite").support_retrieval_mode == "lite"


def test_lite_retriever_reads_bundled_chunks_and_ranks_relevant_pdfs(lite_kb_env: Path) -> None:
    status = retriever.get_knowledge_base_status()
    assert status["retrieval_mode"] == "lite"
    assert status["embedding_model"] == "lite-bm25"
    assert status["index_present"] is True
    assert status["chunk_count"] == 96

    ret_hits = retriever.retrieve_documents("What is your return and refund policy?", top_k=5)
    assert ret_hits
    assert any("Returns_Refund_Cancellation_Policy" in h["source"] for h in ret_hits)
    assert all({"chunk_id", "content", "source", "page", "distance"} <= h.keys() for h in ret_hits)

    cat_hits = retriever.retrieve_documents("Show me Nova X1 Pro 5G smartphone specs", top_k=5)
    assert cat_hits
    assert any("Product_Catalog" in h["source"] for h in cat_hits)

    ship_hits = retriever.retrieve_documents("How long does shipping and delivery take?", top_k=5)
    assert ship_hits
    assert any("Shipping_Delivery_Policy" in h["source"] for h in ship_hits)


def test_lite_retriever_supports_admin_kb_upsert_and_delete(lite_kb_env: Path) -> None:
    base_count = retriever.get_knowledge_base_status()["chunk_count"]
    written = retriever.upsert_document_chunks(
        ids=["kb_demo_p1_c0"],
        documents=["NovaTech SpaceDock HyperCharger supports 240W quantum-safe charging."],
        metadatas=[{"source": "HyperCharger_Addendum.pdf", "page": 1, "doc_id": "doc-demo-1"}],
    )
    assert written == 1
    assert retriever.get_knowledge_base_status()["chunk_count"] == base_count + 1

    hits = retriever.retrieve_documents("HyperCharger 240W", top_k=2)
    assert hits
    assert hits[0]["source"] == "HyperCharger_Addendum.pdf"

    retriever.delete_document_chunks(doc_id="doc-demo-1")
    assert retriever.get_knowledge_base_status()["chunk_count"] == base_count
    after = retriever.retrieve_documents("HyperCharger 240W", top_k=2)
    assert all(h["source"] != "HyperCharger_Addendum.pdf" for h in after)
