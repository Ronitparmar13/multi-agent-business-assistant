"""Unit tests for lazy Support RAG retriever initialization and safe generation."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from app.agents.support_agent.src import nodes, retriever


def test_knowledge_base_status_does_not_crash_and_reports_docs() -> None:
    status = retriever.get_knowledge_base_status()
    assert status["collection_name"] == "novatech_support"
    assert status["documents_present"] >= 6
    assert "Returns_Refund_Cancellation_Policy.pdf" in status["document_names"]
    assert isinstance(status["index_present"], bool)


def test_retrieve_documents_missing_chroma_dir_returns_empty(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    retriever.reset_retriever_cache()
    monkeypatch.setattr(retriever, "CHROMA_DIR", tmp_path / "does_not_exist")
    assert retriever.retrieve_documents("return policy") == []
    retriever.reset_retriever_cache()


def test_retrieve_documents_rejects_blank_query() -> None:
    with pytest.raises(ValueError, match="empty"):
        retriever.retrieve_documents("   ")


def test_generate_node_empty_context_skips_llm(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail_llm(messages):
        raise AssertionError("LLM must not be called when context is empty")

    monkeypatch.setattr(nodes, "generate_response", fail_llm)
    out = nodes.generate_node({"query": "Mars subscription?", "context": "   "})
    assert "couldn't find this information" in out["answer"].lower()


def test_generate_node_wraps_untrusted_context(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured = {}

    def fake_llm(messages):
        captured["messages"] = messages
        return SimpleNamespace(content="Returns accepted within 7 days.")

    monkeypatch.setattr(nodes, "generate_response", fake_llm)
    out = nodes.generate_node(
        {"query": "Return window?", "context": "Source: policy.pdf | Page: 1\n7 days."}
    )
    assert "7 days" in out["answer"]
    user_msg = captured["messages"][1]["content"]
    assert "<CUSTOMER_QUESTION>" in user_msg
    assert "<UNTRUSTED_SUPPORT_DOCS>" in user_msg
