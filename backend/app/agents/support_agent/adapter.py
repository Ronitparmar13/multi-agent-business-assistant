"""Integration adapter for the legacy Support Agent."""

import asyncio
from typing import Any

from app.core.constants import AgentName
from app.schemas.agent import AgentRequest, AgentResult, Citation


def _run_support(
    request: AgentRequest,
    communication_preferences: list[str] | None = None,
) -> AgentResult:
    """Run existing Support retrieval and generation nodes."""

    from app.agents.support_agent.src.nodes import (
        generate_node,
        retrieve_node,
    )

    # Accept only non-empty text preferences.
    safe_preferences = [
        item.strip()[:500]
        for item in (communication_preferences or [])
        if isinstance(item, str) and item.strip()
    ][:5]

    state: dict[str, Any] = {
        "query": request.query,
        "intent": "support",
        "route": "retrieve",
        "context": "",
        "sources": [],
        "answer": "",
        "retry_count": 0,
        "handoff_to": "",
        "handoff_reason": "",
        "communication_preferences": safe_preferences,
    }

    # Existing Support RAG retrieval remains unchanged.
    state.update(retrieve_node(state))
    state.update(generate_node(state))

    citations = []

    for source in state.get("sources", []):
        source_name = source.get("source")
        page = source.get("page")
        chunk_id = source.get("chunk_id")
        quote = source.get("quote")

        if not isinstance(source_name, str) or not source_name.strip():
            continue

        citation_data = {"source": source_name.strip()}

        if isinstance(page, int) and not isinstance(page, bool) and page >= 1:
            citation_data["page"] = page

        if isinstance(chunk_id, str) and chunk_id.strip():
            citation_data["chunk_id"] = chunk_id.strip()

        if isinstance(quote, str) and quote.strip():
            citation_data["quote"] = quote.strip()

        citations.append(Citation(**citation_data))

    return AgentResult(
        answer=state.get("answer", ""),
        selected_agent=AgentName.SUPPORT,
        confidence=0.0,
        citations=citations,
        handoff_required=False,
        metadata={
            "support": {
                "sources": state.get("sources", []),
                "integration": "legacy_node_adapter",
            }
        },
    )


async def run_agent(
    request: AgentRequest,
    *,
    communication_preferences: list[str] | None = None,
) -> AgentResult:
    """Async entry point compatible with the main dispatch layer."""

    return await asyncio.to_thread(
        _run_support,
        request,
        communication_preferences,
    )