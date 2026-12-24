"""Single-turn LangGraph orchestration for specialist agents."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from langgraph.graph import END, START, StateGraph

from app.agents.sales_agent.auth import ActorContext
from app.core.config import Settings
from app.orchestrator.dispatch import dispatch_agent
from app.orchestrator.router import route_request
from app.orchestrator.state import AgentState
from app.schemas.agent import AgentRequest, AgentResult
from app.schemas.routing import RoutingDecision
from app.services.memory.service import get_memory_service

logger = logging.getLogger(__name__)


def _initial_state(request: AgentRequest) -> AgentState:
    """Copy serializable request fields into the graph state."""

    state: AgentState = {
        "query": request.query,
        "user_id": request.user_id,
        "workspace_id": request.workspace_id,
        "conversation_id": request.conversation_id,
        "retry_count": 0,
    }

    if request.message_id:
        state["message_id"] = request.message_id

    dataset_id = request.metadata.get("dataset_id")
    if isinstance(dataset_id, str) and dataset_id.strip():
        state["dataset_id"] = dataset_id.strip()

    return state


async def run_orchestrator(
    request: AgentRequest,
    *,
    actor: ActorContext | None = None,
    db: Any = None,
    analytics_llm_fn: Any = None,
    settings: Settings | None = None,
    storage_dir: Path | None = None,
) -> AgentResult:
    """Classify, retrieve relevant memories, and dispatch one specialist."""

    async def classify_node(_: AgentState) -> AgentState:
        decision = await route_request(request)

        return {
            "selected_agent": decision.selected_agent,
            "confidence": decision.confidence,
            "handoff_required": decision.handoff_required,
            "handoff_reason": decision.reason or "",
        }

    def retrieve_memory_node(state: AgentState) -> AgentState:
        """Retrieve memories scoped to the authenticated user."""

        if actor is None or db is None:
            return {"retrieved_memories": []}

        try:
            memory_service = get_memory_service()

            memories = memory_service.retrieve_memories(
                db,
                actor=actor,
                query=state["query"],
            )

            logger.info(
                "Retrieved %d memories for the authenticated user.",
                len(memories),
            )

            return {"retrieved_memories": memories}

        except Exception:
            logger.exception(
                "Memory retrieval failed. Continuing without memory context."
            )
            return {"retrieved_memories": []}

    async def dispatch_node(state: AgentState) -> AgentState:
        decision = RoutingDecision(
            selected_agent=state["selected_agent"],
            confidence=state.get("confidence", 0.0),
            handoff_required=state.get("handoff_required", False),
            reason=state.get("handoff_reason") or None,
        )

        result = await dispatch_agent(
            request,
            decision,
            actor=actor,
            db=db,
            analytics_llm_fn=analytics_llm_fn,
            settings=settings,
            storage_dir=storage_dir,
            retrieved_memories=state.get("retrieved_memories", []),
        )

        return {
            "selected_agent": result.selected_agent,
            "confidence": result.confidence,
            "handoff_required": result.handoff_required,
            "handoff_to": result.handoff_to or "",
            "handoff_reason": result.handoff_reason or "",
            "answer": result.answer,
            "sources": [
                citation.model_dump(mode="json")
                for citation in result.citations
            ],
            "agent_result": result.model_dump(mode="json"),
        }

    workflow = StateGraph(AgentState)

    workflow.add_node("classify", classify_node)
    workflow.add_node("retrieve_memory", retrieve_memory_node)
    workflow.add_node("dispatch", dispatch_node)

    workflow.add_edge(START, "classify")
    workflow.add_edge("classify", "retrieve_memory")
    workflow.add_edge("retrieve_memory", "dispatch")
    workflow.add_edge("dispatch", END)

    graph = workflow.compile()

    final_state = await graph.ainvoke(_initial_state(request))

    result_data = final_state.get("agent_result")

    if not isinstance(result_data, dict):
        raise RuntimeError(
            "Orchestrator completed without a valid agent result."
        )

    return AgentResult.model_validate(result_data)