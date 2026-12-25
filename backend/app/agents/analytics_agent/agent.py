"""Canonical specialist entry point for the Analytics Agent.

Conforms to the shared WeIntern contract:
``async def run_agent(request: AgentRequest) -> AgentResult``.
Ready for dispatch from the future main Router/Orchestrator without creating
parallel Request/Result schemas.
"""

from __future__ import annotations

from pathlib import Path

from sqlalchemy.orm import Session

from app.agents.analytics_agent.auth import AnalyticsAuthorizationError
from app.agents.analytics_agent.planner import AnalyticsLLMFn
from app.agents.analytics_agent.service import DatasetNotFoundError, run_dataset_query
from app.agents.sales_agent.auth import ActorContext
from app.core.config import Settings
from app.core.constants import MAIN_ROUTER_HANDOFF_TARGET, AgentName
from app.schemas.agent import AgentRequest, AgentResult, Citation
from app.tools.analytics.validation import DatasetValidationError


async def run_agent(
    request: AgentRequest,
    *,
    db: Session | None = None,
    actor: ActorContext | None = None,
    llm_fn: AnalyticsLLMFn | None = None,
    settings: Settings | None = None,
    storage_dir: Path | None = None,
) -> AgentResult:
    """Execute the Analytics specialist for a validated ``AgentRequest``.

    Security invariant: ``request.workspace_id`` alone is never trusted as
    authorization. Callers must pass a verified server-side ``ActorContext``
    matching ``request.workspace_id``.
    """
    if actor is None or not actor.trusted or actor.workspace_id.strip() != request.workspace_id.strip():
        return AgentResult(
            answer="",
            selected_agent=AgentName.ANALYTICS,
            confidence=0.0,
            handoff_required=True,
            handoff_to=MAIN_ROUTER_HANDOFF_TARGET,
            handoff_reason="missing_or_mismatched_trusted_actor",
            metadata={"status": "unauthorized"},
        )

    dataset_id_raw = request.metadata.get("dataset_id")
    dataset_id = dataset_id_raw.strip() if isinstance(dataset_id_raw, str) else ""
    if not dataset_id:
        return AgentResult(
            answer="Please upload or select a CSV or Excel dataset before asking an analytics question.",
            selected_agent=AgentName.ANALYTICS,
            confidence=0.3,
            handoff_required=False,
            metadata={"status": "clarification_needed", "missing": "dataset_id"},
        )

    if db is None:
        return AgentResult(
            answer="",
            selected_agent=AgentName.ANALYTICS,
            confidence=0.0,
            handoff_required=True,
            handoff_to=MAIN_ROUTER_HANDOFF_TARGET,
            handoff_reason="analytics_database_session_unavailable",
            metadata={"status": "unavailable"},
        )

    sheet_raw = request.metadata.get("sheet_name")
    sheet_name = sheet_raw.strip() if isinstance(sheet_raw, str) and sheet_raw.strip() else None

    try:
        response = run_dataset_query(
            db,
            actor=actor,
            dataset_id=dataset_id,
            question=request.query,
            sheet_name=sheet_name,
            llm_fn=llm_fn,
            settings=settings,
            storage_dir=storage_dir,
        )
    except AnalyticsAuthorizationError:
        return AgentResult(
            answer="",
            selected_agent=AgentName.ANALYTICS,
            confidence=0.0,
            handoff_required=True,
            handoff_to=MAIN_ROUTER_HANDOFF_TARGET,
            handoff_reason="analytics_authorization_denied",
            metadata={"status": "forbidden"},
        )
    except (DatasetNotFoundError, DatasetValidationError) as exc:
        return AgentResult(
            answer=str(exc),
            selected_agent=AgentName.ANALYTICS,
            confidence=0.2,
            handoff_required=False,
            metadata={"status": "failed", "error": type(exc).__name__},
        )

    citations: list[Citation] = []
    if response.provenance.filename:
        citations.append(
            Citation(
                source=response.provenance.filename,
                chunk_id=response.provenance.sheet_name or None,
                quote=(
                    f"Columns: {', '.join(response.provenance.columns_used[:10])}"
                    if response.provenance.columns_used
                    else None
                ),
            )
        )

    handoff_req = response.handoff_required
    return AgentResult(
        answer=response.summary,
        selected_agent=AgentName.ANALYTICS,
        confidence=response.execution.confidence,
        citations=citations,
        handoff_required=handoff_req,
        handoff_to=MAIN_ROUTER_HANDOFF_TARGET if handoff_req else None,
        handoff_reason=response.handoff_reason if handoff_req else None,
        metadata={
            "status": response.status,
            "query_id": response.query_id,
            "dataset_id": response.dataset_id,
            "result": response.model_dump(mode="json"),
        },
    )
