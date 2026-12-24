
from __future__ import annotations

from unittest.mock import patch

from langchain_core.messages import AIMessage

from app.services.memory.extractor import extract_memories


def test_extract_valid_memories():
    response = AIMessage(
        content='''
        [
            {
                "memory_type": "preference",
                "content": "Customer prefers email communication.",
                "confidence": 0.95
            },
            {
                "memory_type": "goal",
                "content": "Complete the AI assistant project.",
                "confidence": 0.9
            }
        ]
        '''
    )

    with patch(
        "app.services.memory.extractor.generate_response",
        return_value=response,
    ) as mocked:
        results = extract_memories(
            "Customer prefers email communication.",
            source_agent="support",
        )

    assert len(results) == 2
    assert results[0]["memory_type"] == "preference"
    assert results[1]["memory_type"] == "goal"
    mocked.assert_called_once()


def test_unsupported_memory_type_is_skipped():
    response = AIMessage(
        content='''
        [
            {
                "memory_type": "invalid",
                "content": "Unsupported memory.",
                "confidence": 0.9
            }
        ]
        '''
    )

    with patch(
        "app.services.memory.extractor.generate_response",
        return_value=response,
    ):
        results = extract_memories(
            "Some conversation.",
            source_agent="support",
        )

    assert results == []


def test_malformed_json_returns_empty_list():
    response = AIMessage(content="not valid json")

    with patch(
        "app.services.memory.extractor.generate_response",
        return_value=response,
    ):
        results = extract_memories(
            "Some conversation.",
            source_agent="support",
        )

    assert results == []


def test_empty_conversation_does_not_call_llm():
    with patch(
        "app.services.memory.extractor.generate_response"
    ) as mocked:
        results = extract_memories(
            "   ",
            source_agent="support",
        )

    assert results == []
    mocked.assert_not_called()


def test_llm_failure_returns_empty_list():
    with patch(
        "app.services.memory.extractor.generate_response",
        side_effect=RuntimeError("Simulated model failure"),
    ):
        results = extract_memories(
            "Some conversation.",
            source_agent="support",
        )

    assert results == []


def test_invalid_source_agent_is_rejected():
    with patch(
        "app.services.memory.extractor.generate_response"
    ) as mocked:
        import pytest

        with pytest.raises(ValueError):
            extract_memories(
                "Some conversation.",
                source_agent=" ",
            )

    mocked.assert_not_called()
