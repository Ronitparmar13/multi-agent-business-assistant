
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.agents.sales_agent.auth import ActorContext
from app.api.dependencies import get_current_actor, get_runtime_settings
from app.api.routes import chat as chat_routes
from app.core.config import get_settings
from app.database.models import Conversation, ConversationMessage
from app.database.session import get_db
from app.main import create_app
from app.schemas.agent import AgentResult


def test_authenticated_chat_persists_history_and_extracts_memory(
    db_session,
    monkeypatch,
):
    actor = ActorContext(
        actor_id="user-001",
        workspace_id="workspace-001",
        roles=frozenset({"sales_rep"}),
        trusted=True,
        auth_source="test",
    )

    settings = get_settings()
    app = create_app(settings=settings)

    app.dependency_overrides[get_current_actor] = lambda: actor
    app.dependency_overrides[get_db] = lambda: db_session
    app.dependency_overrides[get_runtime_settings] = lambda: settings

    captured = {}

    async def fake_orchestrator(request, **kwargs):
        captured["request"] = request
        captured["actor"] = kwargs["actor"]
        captured["db"] = kwargs["db"]

        return AgentResult(
            answer="Certainly. I can use email communication.",
            selected_agent="support",
            confidence=0.95,
        )

    class FakeMemoryService:
        def extract_and_save(self, session, **kwargs):
            captured["memory_extraction"] = kwargs
            return [{"memory_id": "memory-test-001"}]

        def process_pending_vector_events(self, session, **kwargs):
            captured["vector_processing"] = kwargs
            return {"processed": 0, "failed": 0}

    monkeypatch.setattr(
        chat_routes,
        "run_orchestrator",
        fake_orchestrator,
    )
    monkeypatch.setattr(
        chat_routes,
        "get_memory_service",
        lambda: FakeMemoryService(),
    )

    # Longer frontend identifiers verify that they are mapped
    # safely to internal UUID database identifiers.
    external_conversation_id = "client-conversation-" + "c" * 60
    external_message_id = "client-message-" + "m" * 60

    with TestClient(app) as client:
        response = client.post(
            "/api/v1/chat/messages",
            json={
                "query": "I prefer email communication.",
                "conversation_id": external_conversation_id,
                "message_id": external_message_id,
            },
        )

    assert response.status_code == 200
    assert response.json()["selected_agent"] == "support"
    assert "email communication" in response.json()["answer"]

    assert captured["actor"] is actor
    assert captured["db"] is db_session
    assert captured["vector_processing"]["actor"] is actor

    conversations = db_session.scalars(
        select(Conversation)
    ).all()

    messages = db_session.scalars(
        select(ConversationMessage)
    ).all()

    assert len(conversations) == 1
    assert len(conversations[0].id) == 36
    assert conversations[0].workspace_id == actor.workspace_id
    assert conversations[0].user_id == actor.actor_id

    assert len(messages) == 2

    user_message = next(
        message for message in messages
        if message.role == "user"
    )
    assistant_message = next(
        message for message in messages
        if message.role == "assistant"
    )

    assert user_message.content == "I prefer email communication."
    assert assistant_message.content == (
        "Certainly. I can use email communication."
    )

    extraction = captured["memory_extraction"]

    assert extraction["actor"] is actor
    assert extraction["conversation_text"] == (
        "User: I prefer email communication."
    )
    assert extraction["source_conversation_id"] == conversations[0].id
    assert extraction["source_message_id"] == user_message.id

    app.dependency_overrides.clear()
