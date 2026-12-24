
import asyncio
from types import SimpleNamespace

from app.agents.support_agent.adapter import _run_support
from app.agents.support_agent.src import nodes
from app.schemas.agent import AgentRequest


def make_request():
    return AgentRequest(
        query="What is the refund policy?",
        user_id="user-001",
        workspace_id="workspace-001",
        conversation_id="conversation-001",
    )


def test_generate_node_separates_preferences_from_support_context(monkeypatch):
    captured = {}

    def fake_generate_response(messages):
        captured["messages"] = messages
        return SimpleNamespace(content="Refund information is available.")

    monkeypatch.setattr(
        nodes,
        "generate_response",
        fake_generate_response,
    )

    result = nodes.generate_node({
        "query": "What is the refund policy?",
        "context": "Refunds are available within 30 days.",
        "communication_preferences": [
            "Prefers concise answers.",
            "Prefers numbered steps.",
        ],
    })

    user_prompt = captured["messages"][1]["content"]
    system_prompt = captured["messages"][0]["content"]

    assert result["answer"] == "Refund information is available."
    assert "Refunds are available within 30 days." in user_prompt
    assert "Prefers concise answers." in user_prompt
    assert "Prefers numbered steps." in user_prompt
    assert "<retrieved_support_context>" in user_prompt
    assert "<communication_preferences>" in user_prompt
    assert "not evidence about company products" in system_prompt


def test_generate_node_handles_missing_and_invalid_preferences(monkeypatch):
    captured = {}

    def fake_generate_response(messages):
        captured["messages"] = messages
        return SimpleNamespace(content="I couldn't find this information.")

    monkeypatch.setattr(
        nodes,
        "generate_response",
        fake_generate_response,
    )

    result = nodes.generate_node({
        "query": "What is the refund policy?",
        "context": "",
        "communication_preferences": [
            "   ",
            None,
            123,
        ],
    })

    user_prompt = captured["messages"][1]["content"]

    assert result["answer"] == "I couldn't find this information."
    assert "No stored communication preferences." in user_prompt


def test_generate_node_limits_preferences_to_five(monkeypatch):
    captured = {}

    def fake_generate_response(messages):
        captured["messages"] = messages
        return SimpleNamespace(content="Response generated.")

    monkeypatch.setattr(
        nodes,
        "generate_response",
        fake_generate_response,
    )

    preferences = [
        f"Preference {number}"
        for number in range(1, 8)
    ]

    nodes.generate_node({
        "query": "Explain the policy.",
        "context": "Policy document context.",
        "communication_preferences": preferences,
    })

    user_prompt = captured["messages"][1]["content"]

    assert "Preference 1" in user_prompt
    assert "Preference 5" in user_prompt
    assert "Preference 6" not in user_prompt
    assert "Preference 7" not in user_prompt


def test_support_adapter_passes_preferences_and_preserves_citations(
    monkeypatch,
):
    captured = {}

    def fake_retrieve_node(state):
        return {
            "context": "Refunds are available within 30 days.",
            "sources": [
                {
                    "source": "refund_policy.pdf",
                    "page": 2,
                    "chunk_id": "chunk-001",
                    "quote": "Refunds are available within 30 days.",
                }
            ],
        }

    def fake_generate_node(state):
        captured["preferences"] = state["communication_preferences"]
        captured["context"] = state["context"]

        return {"answer": "Refunds are available within 30 days."}

    monkeypatch.setattr(nodes, "retrieve_node", fake_retrieve_node)
    monkeypatch.setattr(nodes, "generate_node", fake_generate_node)

    from app.agents.support_agent import adapter

    result = adapter._run_support(
        make_request(),
        communication_preferences=["Prefers concise answers."],
    )

    assert captured["preferences"] == ["Prefers concise answers."]
    assert captured["context"] == "Refunds are available within 30 days."

    assert result.answer == "Refunds are available within 30 days."
    assert len(result.citations) == 1
    assert result.citations[0].source == "refund_policy.pdf"
    assert result.citations[0].page == 2


def test_support_adapter_remains_backward_compatible(monkeypatch):
    def fake_retrieve_node(state):
        return {"context": "Support document context.", "sources": []}

    def fake_generate_node(state):
        assert state["communication_preferences"] == []
        return {"answer": "Normal support response."}

    monkeypatch.setattr(nodes, "retrieve_node", fake_retrieve_node)
    monkeypatch.setattr(nodes, "generate_node", fake_generate_node)

    from app.agents.support_agent import adapter

    result = asyncio.run(adapter.run_agent(make_request()))

    assert result.answer == "Normal support response."
    assert result.selected_agent == "support"
