
from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from app.agents.sales_agent.auth import ActorContext
from app.database.models import MemoryRecord, MemoryVectorOutbox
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


def test_save_memory_creates_sql_record_and_pending_outbox(
    db_session, actor, memory_service
):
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

    # ChromaDB must not be updated before the SQL commit.
    memory_service._chroma_store.add_memory.assert_not_called()

    record = db_session.query(MemoryRecord).one()
    event = db_session.query(MemoryVectorOutbox).one()

    assert record.id == result["memory_id"]
    assert record.dedup_key is not None
    assert event.memory_id == record.id
    assert event.workspace_id == actor.workspace_id
    assert event.user_id == actor.actor_id
    assert event.operation == "upsert"
    assert event.status == "pending"

    db_session.commit()


def test_process_pending_event_after_commit(db_session, actor, memory_service):
    saved = memory_service.save_memory(
        db_session,
        actor=actor,
        source_agent="support",
        memory_type="preference",
        content="Customer prefers email.",
    )

    db_session.commit()

    result = memory_service.process_pending_vector_events(
        db_session,
        actor=actor,
    )

    assert result == {"processed": 1, "failed": 0}

    memory_service._chroma_store.add_memory.assert_called_once()

    event = db_session.query(MemoryVectorOutbox).one()
    assert event.status == "processed"
    assert event.processed_at is not None


def test_chroma_failure_keeps_committed_sql_memory_and_pending_event(
    db_session, actor, memory_service
):
    saved = memory_service.save_memory(
        db_session,
        actor=actor,
        source_agent="support",
        memory_type="preference",
        content="Customer prefers email.",
    )

    db_session.commit()

    memory_service._chroma_store.add_memory.side_effect = RuntimeError(
        "ChromaDB unavailable"
    )

    result = memory_service.process_pending_vector_events(
        db_session,
        actor=actor,
    )

    assert result == {"processed": 0, "failed": 1}

    record = db_session.query(MemoryRecord).filter_by(
        id=saved["memory_id"]
    ).one()

    event = db_session.query(MemoryVectorOutbox).one()

    assert record.is_active is True
    assert event.status == "pending"
    assert event.attempt_count == 1
    assert event.last_error == "RuntimeError"


def test_pending_vector_event_can_be_retried(
    db_session, actor, memory_service
):
    memory_service._chroma_store.add_memory.side_effect = [
        RuntimeError("Temporary failure"),
        None,
    ]

    memory_service.save_memory(
        db_session,
        actor=actor,
        source_agent="support",
        memory_type="preference",
        content="Customer prefers email.",
    )

    db_session.commit()

    first_attempt = memory_service.process_pending_vector_events(
        db_session,
        actor=actor,
    )

    assert first_attempt == {"processed": 0, "failed": 1}

    second_attempt = memory_service.process_pending_vector_events(
        db_session,
        actor=actor,
    )

    assert second_attempt == {"processed": 1, "failed": 0}

    event = db_session.query(MemoryVectorOutbox).one()

    assert event.status == "processed"
    assert event.attempt_count == 1
    assert event.last_error is None


def test_duplicate_memory_is_not_saved_twice(
    db_session, actor, memory_service
):
    first = memory_service.save_memory(
        db_session,
        actor=actor,
        source_agent="support",
        memory_type="preference",
        content="Customer prefers email communication.",
    )

    second = memory_service.save_memory(
        db_session,
        actor=actor,
        source_agent="support",
        memory_type="preference",
        content="  customer   prefers EMAIL communication.  ",
    )

    assert first["memory_id"] == second["memory_id"]

    assert db_session.query(MemoryRecord).count() == 1
    assert db_session.query(MemoryVectorOutbox).count() == 1

    memory_service._chroma_store.add_memory.assert_not_called()


def test_different_users_have_separate_vector_events(
    db_session, actor, memory_service
):
    other_actor = ActorContext(
        actor_id="user-002",
        workspace_id="workspace-001",
        roles=frozenset({"admin"}),
        trusted=True,
        auth_source="test",
    )

    memory_service.save_memory(
        db_session,
        actor=actor,
        source_agent="support",
        memory_type="preference",
        content="Customer prefers email.",
    )

    memory_service.save_memory(
        db_session,
        actor=other_actor,
        source_agent="support",
        memory_type="preference",
        content="Customer prefers phone calls.",
    )

    db_session.commit()

    result = memory_service.process_pending_vector_events(
        db_session,
        actor=actor,
    )

    assert result == {"processed": 1, "failed": 0}
    memory_service._chroma_store.add_memory.assert_called_once()

    events = db_session.query(MemoryVectorOutbox).order_by(
        MemoryVectorOutbox.user_id
    ).all()

    assert events[0].status == "processed"
    assert events[0].user_id == "user-001"

    assert events[1].status == "pending"
    assert events[1].user_id == "user-002"


def test_delete_memory_enqueues_vector_deletion(
    db_session, actor, memory_service
):
    saved = memory_service.save_memory(
        db_session,
        actor=actor,
        source_agent="support",
        memory_type="preference",
        content="Customer prefers email.",
    )

    db_session.commit()

    # Process the original upsert before testing deletion.
    memory_service.process_pending_vector_events(
        db_session,
        actor=actor,
    )

    result = memory_service.delete_memory(
        db_session,
        actor=actor,
        memory_id=saved["memory_id"],
    )

    assert result is True

    # The vector must not be deleted before the SQL commit.
    memory_service._chroma_store.delete_memory.assert_not_called()

    record = db_session.query(MemoryRecord).filter_by(
        id=saved["memory_id"]
    ).one()

    assert record.is_active is False
    assert record.dedup_key is None

    db_session.commit()

    sync_result = memory_service.process_pending_vector_events(
        db_session,
        actor=actor,
    )

    assert sync_result == {"processed": 1, "failed": 0}

    memory_service._chroma_store.delete_memory.assert_called_once_with(
        saved["memory_id"]
    )


def test_delete_unknown_memory_returns_false(
    db_session, actor, memory_service
):
    result = memory_service.delete_memory(
        db_session,
        actor=actor,
        memory_id="nonexistent-memory",
    )

    assert result is False
    assert db_session.query(MemoryVectorOutbox).count() == 0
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

def test_upsert_removes_vector_if_memory_is_deactivated_during_sync(
    db_session, actor, memory_service
):
    saved = memory_service.save_memory(
        db_session,
        actor=actor,
        source_agent="support",
        memory_type="preference",
        content="Customer prefers email.",
    )

    db_session.commit()

    from app.database.models import MemoryRecord

    record = db_session.query(MemoryRecord).filter_by(
        id=saved["memory_id"]
    ).one()

    # Simulate the memory becoming inactive during the ChromaDB upsert.
    with patch(
        "app.services.memory.service.get_memory",
        side_effect=[record, None],
    ):
        result = memory_service.process_pending_vector_events(
            db_session,
            actor=actor,
        )

    assert result == {"processed": 1, "failed": 0}

    memory_service._chroma_store.add_memory.assert_called_once()
    memory_service._chroma_store.delete_memory.assert_called_once_with(
        saved["memory_id"]
    )