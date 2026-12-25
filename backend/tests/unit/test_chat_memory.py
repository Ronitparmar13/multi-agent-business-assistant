from types import SimpleNamespace

from sqlalchemy import select

from app.agents.sales_agent.auth import ActorContext
from app.api.routes.chat import (
    _extract_user_memories,
    _persist_chat_history,
)
from app.core.constants import AgentName
from app.database.models import Conversation, ConversationMessage
from app.schemas.agent import AgentRequest, AgentResult


def make_actor(role="sales_rep"):
    return ActorContext(
        actor_id="user-001",
        workspace_id="workspace-001",
        roles=frozenset({role}),
        trusted=True,
        auth_source="test",
    )


def make_request():
    return AgentRequest(
        query="I prefer email communication.",
        user_id="user-001",
        workspace_id="workspace-001",
        conversation_id="client-conversation-001",
        message_id="client-message-001",
    )


def make_result():
    return AgentResult(
        answer="Certainly. I will use email communication.",
        selected_agent=AgentName.SUPPORT,
        confidence=0.9,
    )


def test_persist_chat_history_saves_both_messages(db_session):
    actor = make_actor()

    conversation, user_message = _persist_chat_history(
        db_session,
        actor=actor,
        agent_request=make_request(),
        result=make_result(),
    )

    messages = db_session.scalars(
        select(ConversationMessage).where(
            ConversationMessage.conversation_id == conversation.id
        )
    ).all()

    assert len(messages) == 2
    assert user_message.role == "user"
    assert user_message.content == "I prefer email communication."

    assistant_message = next(
        message for message in messages
        if message.role == "assistant"
    )

    assert assistant_message.content.startswith("Certainly")
    assert assistant_message.source_agent == "support"


def test_persist_chat_history_allows_viewer(db_session):
    actor = make_actor(role="viewer")

    conversation, user_message = _persist_chat_history(
        db_session,
        actor=actor,
        agent_request=make_request(),
        result=make_result(),
    )

    assert conversation.user_id == actor.actor_id
    assert user_message.user_id == actor.actor_id


def test_memory_extraction_uses_only_user_message(
    db_session,
    monkeypatch,
):
    actor = make_actor()
    request = make_request()
    result = make_result()

    conversation, user_message = _persist_chat_history(
        db_session,
        actor=actor,
        agent_request=request,
        result=result,
    )

    captured = {}

    class FakeMemoryService:
        def extract_and_save(self, session, **kwargs):
            captured.update(kwargs)
            return [{"memory_id": "memory-001"}]

        def process_pending_vector_events(self, session, **kwargs):
            captured["vector_processing"] = kwargs
            return {"processed": 0, "failed": 0}

    monkeypatch.setattr(
        "app.api.routes.chat.get_memory_service",
        lambda: FakeMemoryService(),
    )

    settings = SimpleNamespace(
        memory_enabled=True,
        memory_extraction_enabled=True,
    )

    _extract_user_memories(
        db_session,
        actor=actor,
        settings=settings,
        agent_request=request,
        result=result,
        conversation=conversation,
        user_message=user_message,
    )

    assert captured["actor"] == actor
    assert captured["conversation_text"] == (
        "User: I prefer email communication."
    )
    assert captured["source_agent"] == "support"
    assert captured["source_conversation_id"] == conversation.id
    assert captured["source_message_id"] == user_message.id

    # Verify pending vector events are processed for the authenticated actor.
    assert captured["vector_processing"]["actor"] == actor


def test_viewer_does_not_trigger_memory_extraction(
    db_session,
    monkeypatch,
):
    actor = make_actor(role="viewer")

    conversation, user_message = _persist_chat_history(
        db_session,
        actor=actor,
        agent_request=make_request(),
        result=make_result(),
    )

    def unexpected_memory_service():
        raise AssertionError(
            "Viewer must not trigger memory extraction."
        )

    monkeypatch.setattr(
        "app.api.routes.chat.get_memory_service",
        unexpected_memory_service,
    )

    _extract_user_memories(
        db_session,
        actor=actor,
        settings=SimpleNamespace(
            memory_enabled=True,
            memory_extraction_enabled=True,
        ),
        agent_request=make_request(),
        result=make_result(),
        conversation=conversation,
        user_message=user_message,
    )


def test_memory_extraction_failure_does_not_raise(
    db_session,
    monkeypatch,
):
    actor = make_actor()

    conversation, user_message = _persist_chat_history(
        db_session,
        actor=actor,
        agent_request=make_request(),
        result=make_result(),
    )

    class FailingMemoryService:
        def extract_and_save(self, session, **kwargs):
            raise RuntimeError("Simulated extraction failure.")

        def process_pending_vector_events(self, session, **kwargs):
            return {"processed": 0, "failed": 0}

    monkeypatch.setattr(
        "app.api.routes.chat.get_memory_service",
        lambda: FailingMemoryService(),
    )

    _extract_user_memories(
        db_session,
        actor=actor,
        settings=SimpleNamespace(
            memory_enabled=True,
            memory_extraction_enabled=True,
        ),
        agent_request=make_request(),
        result=make_result(),
        conversation=conversation,
        user_message=user_message,
    )

    # Conversation history must remain committed.
    stored_messages = db_session.scalars(
        select(ConversationMessage).where(
            ConversationMessage.conversation_id == conversation.id
        )
    ).all()

    assert len(stored_messages) == 2