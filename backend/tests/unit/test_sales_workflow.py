from __future__ import annotations

import asyncio

import pytest
from sqlalchemy.exc import OperationalError

from app.agents.sales_agent import workflow as sales_workflow
from app.agents.sales_agent.auth import ActorContext, SalesAuthorizationError, SalesRole
from app.agents.sales_agent.schemas import LeadExtractionResult, LeadFields
from app.agents.sales_agent.workflow import (
    SalesPersistenceError,
    SalesWorkflowService,
    get_persisted_lead,
    list_persisted_leads,
    process_extraction_and_persist_lead,
    run_sales_lead_workflow,
    update_persisted_lead,
)
from app.database.models import Lead, LeadStatus
from app.schemas.agent import AgentRequest


def _actor(
    workspace_id: str = "ws-alpha",
    *,
    actor_id: str = "rep-1",
    roles: frozenset[str] = frozenset({SalesRole.SALES_REP.value}),
    trusted: bool = True,
) -> ActorContext:
    return ActorContext(
        actor_id=actor_id,
        workspace_id=workspace_id,
        roles=roles,
        trusted=trusted,
        auth_source="unit-test",
    )


def _valid_extraction() -> LeadExtractionResult:
    return LeadExtractionResult(
        status="success",
        fields=LeadFields(
            contact_name="Meera Shah",
            contact_email="meera@example.com",
            company="Bright Retail",
            interest="inventory automation",
            budget="$15,000",
            timeline="Q2 2027",
        ),
        evidence={
            "contact_name": "Meera Shah",
            "contact_email": "meera@example.com",
            "company": "Bright Retail",
            "interest": "inventory automation",
            "budget": "budget is $15,000",
            "timeline": "by Q2 2027",
        },
    )


def test_process_extraction_scores_and_persists_new_lead_without_auto_qualifying(
    db_session,
) -> None:
    actor = _actor("ws-alpha")
    result = process_extraction_and_persist_lead(
        db_session,
        actor=actor,
        extraction=_valid_extraction(),
        source="web_chat",
        idempotency_key="req-001",
    )
    db_session.commit()

    assert result.outcome == "persisted"
    assert result.lead_id is not None
    assert result.lead is not None
    assert result.lead.workspace_id == "ws-alpha"
    assert result.lead.status == LeadStatus.NEW.value
    assert result.completeness is not None
    assert result.qualification is not None
    assert result.qualification.auto_qualified is False
    assert result.qualification.qualification_score == 95.0
    assert result.completeness.lead_data_completeness_score == 90.0
    assert result.lead.lead_score == 95.0
    assert result.lead.scoring_breakdown is not None
    assert result.lead.scoring_breakdown["lead_score_source"] == "qualification"
    assert result.lead.scoring_breakdown["completeness"]["lead_data_completeness_score"] == 90.0
    assert result.lead.scoring_breakdown["qualification"]["qualification_score"] == 95.0


def test_failed_and_empty_extractions_are_rejected_without_db_writes(db_session) -> None:
    actor = _actor("ws-alpha")

    failed = process_extraction_and_persist_lead(
        db_session,
        actor=actor,
        extraction=LeadExtractionResult(
            status="failed",
            errors=["Malformed JSON in extraction response."],
        ),
    )
    assert failed.outcome == "rejected"
    assert failed.lead_id is None
    assert failed.reason == "extraction_failed"
    assert failed.errors == ["Malformed JSON in extraction response."]

    empty = process_extraction_and_persist_lead(
        db_session,
        actor=actor,
        extraction=LeadExtractionResult(status="success", fields=LeadFields()),
    )
    assert empty.outcome == "rejected"
    assert empty.lead_id is None
    assert empty.reason == "no_usable_lead_fields"

    assert db_session.query(Lead).count() == 0


def test_idempotency_key_returns_existing_lead_without_duplicate_row(db_session) -> None:
    actor = _actor("ws-alpha")

    first = process_extraction_and_persist_lead(
        db_session,
        actor=actor,
        extraction=_valid_extraction(),
        idempotency_key="same-key",
    )
    db_session.commit()

    second = process_extraction_and_persist_lead(
        db_session,
        actor=actor,
        extraction=_valid_extraction(),
        idempotency_key="same-key",
    )
    assert first.outcome == "persisted"
    assert second.outcome == "duplicate"
    assert second.lead_id == first.lead_id
    assert db_session.query(Lead).count() == 1

    # Different workspace can safely reuse the same idempotency key.
    other_ws = process_extraction_and_persist_lead(
        db_session,
        actor=_actor("ws-beta"),
        extraction=_valid_extraction(),
        idempotency_key="same-key",
    )
    db_session.commit()
    assert other_ws.outcome == "persisted"
    assert other_ws.lead_id != first.lead_id
    assert db_session.query(Lead).count() == 2


def test_workspace_isolation_and_untrusted_actor_rejection(db_session) -> None:
    alpha = _actor("ws-alpha")
    beta = _actor("ws-beta")
    untrusted = _actor("ws-alpha", trusted=False)
    viewer = _actor("ws-alpha", roles=frozenset({SalesRole.VIEWER.value}))

    created = process_extraction_and_persist_lead(
        db_session,
        actor=alpha,
        extraction=_valid_extraction(),
    )
    db_session.commit()
    assert created.lead_id is not None

    with pytest.raises(SalesAuthorizationError):
        process_extraction_and_persist_lead(
            db_session,
            actor=untrusted,
            extraction=_valid_extraction(),
        )

    with pytest.raises(SalesAuthorizationError):
        process_extraction_and_persist_lead(
            db_session,
            actor=alpha,
            workspace_id="ws-beta",
            extraction=_valid_extraction(),
        )

    with pytest.raises(SalesAuthorizationError):
        process_extraction_and_persist_lead(
            db_session,
            actor=viewer,
            extraction=_valid_extraction(),
        )

    # Viewer can read inside own workspace but not across workspaces.
    assert get_persisted_lead(db_session, actor=viewer, lead_id=created.lead_id) is not None
    assert get_persisted_lead(db_session, actor=beta, lead_id=created.lead_id) is None
    assert list_persisted_leads(db_session, actor=beta) == []
    assert (
        update_persisted_lead(
            db_session,
            actor=beta,
            lead_id=created.lead_id,
            company="Hijacked Co",
        )
        is None
    )

    updated = update_persisted_lead(
        db_session,
        actor=alpha,
        lead_id=created.lead_id,
        company="Bright Retail Pvt Ltd",
        status=LeadStatus.CONTACTED.value,
    )
    db_session.commit()
    assert updated is not None
    assert updated.company == "Bright Retail Pvt Ltd"
    assert updated.status == LeadStatus.CONTACTED.value


def test_database_failure_raises_sanitized_persistence_error(
    db_session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def boom(*args, **kwargs):
        raise OperationalError("INSERT INTO leads SECRET", {}, Exception("disk full"))

    monkeypatch.setattr(sales_workflow, "create_lead", boom)

    with pytest.raises(SalesPersistenceError, match="database error"):
        process_extraction_and_persist_lead(
            db_session,
            actor=_actor("ws-alpha"),
            extraction=_valid_extraction(),
        )


def test_run_sales_lead_workflow_rejects_mismatched_request_workspace(db_session) -> None:
    request = AgentRequest(
        query="I am Meera from Bright Retail",
        user_id="user-1",
        workspace_id="ws-beta",
        conversation_id="conv-1",
        message_id="msg-1",
    )

    async def fake_extract(query: str) -> LeadExtractionResult:
        return _valid_extraction()

    with pytest.raises(SalesAuthorizationError, match="workspace mismatch"):
        asyncio.run(
            run_sales_lead_workflow(
                db_session,
                actor=_actor("ws-alpha"),
                request=request,
                extract_fn=fake_extract,
            )
        )


def test_workflow_service_facade_round_trip(db_session) -> None:
    service = SalesWorkflowService()
    actor = _actor("ws-alpha")
    request = AgentRequest(
        query="I am Meera Shah from Bright Retail, email meera@example.com.",
        user_id="user-1",
        workspace_id="ws-alpha",
        conversation_id="conv-1",
        message_id="msg-1",
    )

    async def fake_extract(query: str) -> LeadExtractionResult:
        return _valid_extraction()

    res = asyncio.run(
        service.run_lead_workflow(
            db_session,
            actor=actor,
            request=request,
            source="inbound_form",
            idempotency_key="facade-1",
            extract_fn=fake_extract,
        )
    )
    db_session.commit()
    assert res.outcome == "persisted"
    assert res.lead_id is not None

    loaded = service.get_lead(db_session, actor=actor, lead_id=res.lead_id)
    assert loaded is not None
    assert loaded.source == "inbound_form"
    assert len(service.list_leads(db_session, actor=actor)) == 1
