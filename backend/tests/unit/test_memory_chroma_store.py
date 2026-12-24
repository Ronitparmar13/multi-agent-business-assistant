
from __future__ import annotations

import pytest

from app.services.memory.chroma_store import MemoryChromaStore


@pytest.fixture
def chroma_store(tmp_path, monkeypatch):
    from app.core.config import get_settings

    settings = get_settings()
    monkeypatch.setattr(
        settings,
        "memory_chroma_dir",
        str(tmp_path / "memory_chroma"),
    )
    monkeypatch.setattr(
        settings,
        "memory_collection_name",
        "test_business_assistant_memory",
    )
    monkeypatch.setattr(settings, "memory_enabled", True)
    monkeypatch.setattr(
        settings,
        "memory_embedding_model",
        "sentence-transformers/all-MiniLM-L6-v2",
    )
    monkeypatch.setattr(settings, "memory_top_k", 5)
    monkeypatch.setattr(settings, "memory_min_similarity", 0.0)

    return MemoryChromaStore()


def test_add_and_search_memory(chroma_store):
    chroma_store.add_memory(
        memory_id="memory-1",
        content="Customer prefers email communication.",
        workspace_id="ws-a",
        user_id="user-a",
        source_agent="support",
        memory_type="preference",
        confidence=0.95,
    )

    results = chroma_store.search_memories(
        query="How does the customer prefer communication?",
        workspace_id="ws-a",
        user_id="user-a",
        min_similarity=0.0,
    )

    assert results
    assert results[0]["memory_id"] == "memory-1"
    assert results[0]["user_id"] == "user-a"


def test_search_isolates_users_and_workspaces(chroma_store):
    chroma_store.add_memory(
        memory_id="memory-user-a",
        content="Customer prefers email communication.",
        workspace_id="ws-a",
        user_id="user-a",
        source_agent="support",
        memory_type="preference",
        confidence=0.9,
    )

    chroma_store.add_memory(
        memory_id="memory-user-b",
        content="Customer prefers phone communication.",
        workspace_id="ws-a",
        user_id="user-b",
        source_agent="sales",
        memory_type="preference",
        confidence=0.9,
    )

    chroma_store.add_memory(
        memory_id="memory-other-workspace",
        content="Customer prefers written communication.",
        workspace_id="ws-b",
        user_id="user-a",
        source_agent="support",
        memory_type="preference",
        confidence=0.9,
    )

    results = chroma_store.search_memories(
        query="Customer communication preference",
        workspace_id="ws-a",
        user_id="user-a",
        min_similarity=0.0,
    )

    assert results
    assert all(item["workspace_id"] == "ws-a" for item in results)
    assert all(item["user_id"] == "user-a" for item in results)


def test_delete_memory(chroma_store):
    chroma_store.add_memory(
        memory_id="memory-delete",
        content="Temporary memory for deletion testing.",
        workspace_id="ws-a",
        user_id="user-a",
        source_agent="support",
        memory_type="project_context",
        confidence=0.9,
    )

    chroma_store.delete_memory("memory-delete")

    results = chroma_store.search_memories(
        query="Temporary memory deletion testing",
        workspace_id="ws-a",
        user_id="user-a",
        min_similarity=0.0,
    )

    assert not any(
        item["memory_id"] == "memory-delete"
        for item in results
    )


def test_delete_user_memories(chroma_store):
    chroma_store.add_memory(
        memory_id="memory-user-a-1",
        content="First user memory.",
        workspace_id="ws-a",
        user_id="user-a",
        source_agent="support",
        memory_type="preference",
        confidence=0.9,
    )

    chroma_store.add_memory(
        memory_id="memory-user-b-1",
        content="Second user memory.",
        workspace_id="ws-a",
        user_id="user-b",
        source_agent="sales",
        memory_type="goal",
        confidence=0.9,
    )

    chroma_store.delete_user_memories(
        workspace_id="ws-a",
        user_id="user-a",
    )

    remaining = chroma_store.search_memories(
        query="user memory",
        workspace_id="ws-a",
        user_id="user-b",
        min_similarity=0.0,
    )

    assert any(
        item["memory_id"] == "memory-user-b-1"
        for item in remaining
    )


def test_invalid_inputs_are_rejected(chroma_store):
    with pytest.raises(ValueError):
        chroma_store.add_memory(
            memory_id="memory-invalid",
            content=" ",
            workspace_id="ws-a",
            user_id="user-a",
            source_agent="support",
            memory_type="preference",
            confidence=0.9,
        )

    with pytest.raises(ValueError):
        chroma_store.add_memory(
            memory_id="memory-invalid",
            content="Valid content.",
            workspace_id="ws-a",
            user_id="user-a",
            source_agent="support",
            memory_type="preference",
            confidence=1.5,
        )

    with pytest.raises(ValueError):
        chroma_store.search_memories(
            query=" ",
            workspace_id="ws-a",
            user_id="user-a",
        )
