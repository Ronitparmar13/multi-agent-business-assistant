
from __future__ import annotations

import pytest
from sqlalchemy import select

from app.database.models import (
    Conversation,
    ConversationMessage,
    MemoryRecord,
)
from app.services.memory.repository import (
    create_memory,
    deactivate_memory,
    get_memory,
    list_memories,
    get_or_create_conversation,
    create_conversation_message,
)


def test_create_memory_and_preserve_transaction_ownership(db_session):
    record = create_memory(
        db_session,
        workspace_id="ws-a",
        user_id="user-a",
        source_agent="support",
        memory_type="preference",
        content="Customer prefers email.",
        confidence=0.95,
    )

    assert record.workspace_id == "ws-a"
    assert record.user_id == "user-a"
    assert record.chroma_id == record.id

    db_session.rollback()

    stored = db_session.scalar(
        select(MemoryRecord).where(MemoryRecord.id == record.id)
    )
    assert stored is None


def test_memory_is_scoped_to_workspace_and_user(db_session):
    record = create_memory(
        db_session,
        workspace_id="ws-a",
        user_id="user-a",
        source_agent="support",
        memory_type="preference",
        content="Customer prefers email.",
    )
    db_session.commit()

    assert get_memory(
        db_session,
        workspace_id="ws-a",
        user_id="user-a",
        memory_id=record.id,
    ) is not None

    assert get_memory(
        db_session,
        workspace_id="ws-a",
        user_id="user-b",
        memory_id=record.id,
    ) is None

    assert get_memory(
        db_session,
        workspace_id="ws-b",
        user_id="user-a",
        memory_id=record.id,
    ) is None


def test_list_memories_is_scoped_to_user(db_session):
    create_memory(
        db_session,
        workspace_id="ws-a",
        user_id="user-a",
        source_agent="support",
        memory_type="preference",
        content="Email preference.",
    )
    create_memory(
        db_session,
        workspace_id="ws-a",
        user_id="user-b",
        source_agent="sales",
        memory_type="goal",
        content="Increase sales.",
    )
    db_session.commit()

    results = list_memories(
        db_session,
        workspace_id="ws-a",
        user_id="user-a",
    )

    assert len(results) == 1
    assert results[0].content == "Email preference."


def test_deactivate_memory_excludes_it_from_active_reads(db_session):
    record = create_memory(
        db_session,
        workspace_id="ws-a",
        user_id="user-a",
        source_agent="support",
        memory_type="preference",
        content="Customer prefers email.",
    )
    db_session.commit()

    deactivated = deactivate_memory(
        db_session,
        workspace_id="ws-a",
        user_id="user-a",
        memory_id=record.id,
    )
    assert deactivated is not None
    assert deactivated.is_active is False
    db_session.commit()

    assert get_memory(
        db_session,
        workspace_id="ws-a",
        user_id="user-a",
        memory_id=record.id,
    ) is None

    inactive = get_memory(
        db_session,
        workspace_id="ws-a",
        user_id="user-a",
        memory_id=record.id,
        active_only=False,
    )
    assert inactive is not None
    assert inactive.is_active is False


def test_invalid_memory_input_is_rejected(db_session):
    with pytest.raises(ValueError):
        create_memory(
            db_session,
            workspace_id="",
            user_id="user-a",
            source_agent="support",
            memory_type="preference",
            content="Test",
        )

    with pytest.raises(ValueError):
        create_memory(
            db_session,
            workspace_id="ws-a",
            user_id="",
            source_agent="support",
            memory_type="preference",
            content="Test",
        )

    with pytest.raises(ValueError):
        create_memory(
            db_session,
            workspace_id="ws-a",
            user_id="user-a",
            source_agent="support",
            memory_type="preference",
            content="Test",
            confidence=1.5,
        )

    with pytest.raises(ValueError):
        create_memory(
            db_session,
            workspace_id="ws-a",
            user_id="user-a",
            source_agent="support",
            memory_type="preference",
            content="   ",
        )


def test_source_conversation_must_belong_to_same_user(db_session):
    conversation = Conversation(
        workspace_id="ws-a",
        user_id="user-a",
    )
    db_session.add(conversation)
    db_session.commit()

    with pytest.raises(ValueError):
        create_memory(
            db_session,
            workspace_id="ws-a",
            user_id="user-b",
            source_agent="support",
            memory_type="project_context",
            content="Project context.",
            source_conversation_id=conversation.id,
        )


def test_source_message_must_belong_to_same_conversation(db_session):
    conversation_a = Conversation(
        workspace_id="ws-a",
        user_id="user-a",
    )
    conversation_b = Conversation(
        workspace_id="ws-a",
        user_id="user-a",
    )
    db_session.add_all([conversation_a, conversation_b])
    db_session.flush()

    message = ConversationMessage(
        conversation_id=conversation_a.id,
        workspace_id="ws-a",
        user_id="user-a",
        role="user",
        content="Project information.",
        message_id="message-test-1",
    )
    db_session.add(message)
    db_session.commit()

    with pytest.raises(ValueError):
        create_memory(
            db_session,
            workspace_id="ws-a",
            user_id="user-a",
            source_agent="support",
            memory_type="project_context",
            content="Project context.",
            source_conversation_id=conversation_b.id,
            source_message_id=message.id,
        )

def test_get_or_create_conversation_is_idempotent_and_scoped(db_session):
    conversation = get_or_create_conversation(
        db_session,
        workspace_id="ws-a",
        user_id="user-a",
        external_conversation_id="frontend-conversation-001",
        title="Refund policy discussion",
    )

    same_conversation = get_or_create_conversation(
        db_session,
        workspace_id="ws-a",
        user_id="user-a",
        external_conversation_id="frontend-conversation-001",
        title="Another title",
    )

    other_user_conversation = get_or_create_conversation(
        db_session,
        workspace_id="ws-a",
        user_id="user-b",
        external_conversation_id="frontend-conversation-001",
    )

    other_workspace_conversation = get_or_create_conversation(
        db_session,
        workspace_id="ws-b",
        user_id="user-a",
        external_conversation_id="frontend-conversation-001",
    )

    assert conversation.id == same_conversation.id
    assert len(conversation.id) == 36
    assert other_user_conversation.id != conversation.id
    assert other_workspace_conversation.id != conversation.id
    assert conversation.title == "Refund policy discussion"


def test_create_conversation_message_and_preserve_transaction_ownership(db_session):
    conversation = get_or_create_conversation(
        db_session,
        workspace_id="ws-a",
        user_id="user-a",
        external_conversation_id="conversation-001",
    )

    message = create_conversation_message(
        db_session,
        workspace_id="ws-a",
        user_id="user-a",
        conversation_id=conversation.id,
        external_message_id="frontend-message-001",
        role="user",
        content="I prefer email communication.",
    )

    assert message.conversation_id == conversation.id
    assert message.workspace_id == "ws-a"
    assert message.user_id == "user-a"
    assert message.role == "user"
    assert message.content == "I prefer email communication."
    assert len(message.message_id) == 36

    db_session.rollback()

    stored_conversation = db_session.scalar(
        select(Conversation).where(Conversation.id == conversation.id)
    )
    stored_message = db_session.scalar(
        select(ConversationMessage).where(
            ConversationMessage.message_id == message.message_id
        )
    )

    assert stored_conversation is None
    assert stored_message is None


def test_create_conversation_message_is_idempotent(db_session):
    conversation = get_or_create_conversation(
        db_session,
        workspace_id="ws-a",
        user_id="user-a",
        external_conversation_id="conversation-002",
    )

    first_message = create_conversation_message(
        db_session,
        workspace_id="ws-a",
        user_id="user-a",
        conversation_id=conversation.id,
        external_message_id="message-002",
        role="user",
        content="Please send updates by email.",
    )

    duplicate_message = create_conversation_message(
        db_session,
        workspace_id="ws-a",
        user_id="user-a",
        conversation_id=conversation.id,
        external_message_id="message-002",
        role="user",
        content="Please send updates by email.",
    )

    stored_messages = db_session.scalars(
        select(ConversationMessage).where(
            ConversationMessage.conversation_id == conversation.id
        )
    ).all()

    assert first_message.id == duplicate_message.id
    assert len(stored_messages) == 1


def test_conversation_message_rejects_wrong_owner_and_invalid_role(db_session):
    conversation = get_or_create_conversation(
        db_session,
        workspace_id="ws-a",
        user_id="user-a",
        external_conversation_id="conversation-003",
    )

    with pytest.raises(ValueError):
        create_conversation_message(
            db_session,
            workspace_id="ws-b",
            user_id="user-a",
            conversation_id=conversation.id,
            external_message_id="message-003",
            role="user",
            content="Test message",
        )

    with pytest.raises(ValueError):
        create_conversation_message(
            db_session,
            workspace_id="ws-a",
            user_id="user-a",
            conversation_id=conversation.id,
            external_message_id="message-004",
            role="system",
            content="Invalid role",
        )
