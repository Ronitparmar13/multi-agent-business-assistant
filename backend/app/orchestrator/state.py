"""Shared LangGraph state.

``SupportState`` in ``agents/support_agent/src/state.py`` remains the Support
RAG graph contract until an explicit migration. New graphs should use
``AgentState``. Fields below include Support-compatible names so an orchestrator
can copy values without renaming.
"""

from __future__ import annotations

from typing import Any, Literal, TypedDict


class AgentState(TypedDict, total=False):
    """Minimal shared graph state. Large blobs belong in stores, not here."""

    query: str
    user_id: str
    workspace_id: str
    conversation_id: str
    message_id: str
    selected_agent: str
    confidence: float
    handoff_required: bool
    agent_result: dict[str, Any]
    dataset_id: str

    # Shared memory context (internal, authenticated)
    retrieved_memories: list[dict[str, Any]]

    # SupportState-compatible fields (do not remove until Support migrates)
    intent: Literal["support", "sales", "analytics", "unknown"]
    route: Literal["retrieve", "handoff", "fallback"]
    context: str
    sources: list[dict[str, Any]]
    answer: str
    retry_count: int
    handoff_to: str
    handoff_reason: str
