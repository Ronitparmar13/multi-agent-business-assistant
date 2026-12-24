
from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from app.agents.sales_agent.auth import ActorContext
from app.services.memory.service import MemoryService


@pytest.fixture
def actor():
    return ActorContext(
        actor_id="user-001",
        workspace_id="workspace-001",
        roles=frozenset({"admin"}),
        trusted=True,
        auth_source="test",
    )


@pytest.fixture
def memory_service():
    service = MemoryService()
    service._chroma_store = MagicMock()
    return service


def test_save_memory_success(db_session, actor, memory_service):
    result = memory_service.save_memory(
        db_session,
        actor=actor,
        source_agent="support",
        memory_type="preference",
        content="Customer prefers email communication.",
        confidence=0.95,
    )

    assert result["memory_type"] == "preference"
    assert result["content"] == "Customer prefers email communication."

    memory_service._chroma_store.add_memory.assert_called_once()

    db_session.commit()


def test_chroma_failure_removes_pending_sql_record(
    db_session, actor, memory_service
):
    memory_service._chroma_store.add_memory.side_effect = RuntimeError(
        "ChromaDB unavailable"
    )

    with pytest.raises(RuntimeError, match="ChromaDB unavailable"):
        memory_service.save_memory(
            db_session,
            actor=actor,
            source_agent="support",
            memory_type="preference",
            content="Customer prefers email communication.",
        )

    from app.database.models import MemoryRecord

    records = db_session.query(MemoryRecord).all()
    assert records == []


def test_delete_memory_does_not_delete_chroma_vector(
    db_session, actor, memory_service
):
    saved = memory_service.save_memory(
        db_session,
        actor=actor,
        source_agent="support",
        memory_type="preference",
        content="Customer prefers email communication.",
    )
    db_session.commit()

    result = memory_service.delete_memory(
        db_session,
        actor=actor,
        memory_id=saved["memory_id"],
    )

    assert result is True
    memory_service._chroma_store.delete_memory.assert_not_called()

    db_session.commit()


def test_delete_unknown_memory_returns_false(
    db_session, actor, memory_service
):
    result = memory_service.delete_memory(
        db_session,
        actor=actor,
        memory_id="nonexistent-memory",
    )

    assert result is False
    memory_service._chroma_store.delete_memory.assert_not_called()


def test_viewer_cannot_save_memory(db_session, memory_service):
    viewer = ActorContext(
        actor_id="viewer-001",
        workspace_id="workspace-001",
        roles=frozenset({"viewer"}),
        trusted=True,
        auth_source="test",
    )

    with pytest.raises(PermissionError):
        memory_service.save_memory(
            db_session,
            actor=viewer,
            source_agent="support",
            memory_type="preference",
            content="Customer prefers email communication.",
        )

    memory_service._chroma_store.add_memory.assert_not_called()


def test_untrusted_actor_cannot_read_memories(
    db_session, memory_service
):
    untrusted_actor = ActorContext(
        actor_id="user-001",
        workspace_id="workspace-001",
        roles=frozenset({"admin"}),
        trusted=False,
        auth_source="test",
    )

    with pytest.raises(PermissionError):
        memory_service.retrieve_memories(
            db_session,
            actor=untrusted_actor,
            query="customer preferences",
        )

    memory_service._chroma_store.search_memories.assert_not_called()


def test_extract_and_save_continues_after_one_save_failure(
    db_session, actor, memory_service
):
    extracted = [
        {
            "memory_type": "preference",
            "content": "Customer prefers email.",
            "confidence": 0.9,
        },
        {
            "memory_type": "goal",
            "content": "Complete onboarding.",
            "confidence": 0.85,
        },
    ]

    with patch(
        "app.services.memory.service.extract_memories",
        return_value=extracted,
    ):
        with patch.object(
            memory_service,
            "save_memory",
            side_effect=[
                RuntimeError("Simulated save failure"),
                {
                    "memory_id": "memory-002",
                    "memory_type": "goal",
                    "content": "Complete onboarding.",
                    "confidence": 0.85,
                },
            ],
        ):
            results = memory_service.extract_and_save(
                db_session,
                actor=actor,
                source_agent="support",
                conversation_text="A sample conversation.",
            )

    assert len(results) == 1
    assert results[0]["memory_type"] == "goal"
