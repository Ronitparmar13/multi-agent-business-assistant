from __future__ import annotations

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from app.database.models import Base, Lead, LeadStatus
from app.database.session import get_engine, get_session_factory, reset_engine
from app.orchestrator.state import AgentState


def _new_session():
    return get_session_factory()()


def test_lead_persists_with_workspace_scope(memory_settings) -> None:
    reset_engine()
    engine = get_engine()
    Base.metadata.create_all(engine)
    session = _new_session()

    lead = Lead(
        workspace_id="ws-1",
        contact_name="Asha Patel",
        contact_email="asha@example.com",
        contact_phone="+91-00000",
        company="Example Tech",
        interest="Bulk earbuds",
        budget="5-10 Lakh",
        timeline="this quarter",
        lead_score=72.5,
        scoring_breakdown={"budget": 20, "timeline": 15, "fit": 37.5},
        status=LeadStatus.QUALIFIED.value,
        source="chat",
    )
    session.add(lead)
    session.commit()

    stored = session.get(Lead, lead.id)
    assert stored is not None
    assert stored.workspace_id == "ws-1"
    assert stored.contact_email == "asha@example.com"
    assert stored.scoring_breakdown["fit"] == 37.5
    assert stored.status == "qualified"
    assert stored.created_at is not None
    session.close()


def test_lead_table_name_is_canonical(memory_settings) -> None:
    assert Lead.__tablename__ == "leads"
    column_names = {column.name for column in Lead.__table__.columns}
    assert {
        "workspace_id",
        "contact_name",
        "contact_email",
        "contact_phone",
        "company",
        "interest",
        "budget",
        "timeline",
        "lead_score",
        "scoring_breakdown",
        "status",
        "source",
        "created_at",
        "updated_at",
    }.issubset(column_names)


def test_lead_status_defaults_to_new_at_orm_and_database_level(db_session) -> None:
    lead = Lead(workspace_id="ws-1")
    db_session.add(lead)
    db_session.commit()
    db_session.expire_all()
    stored = db_session.scalars(select(Lead).where(Lead.id == lead.id)).one()
    assert stored.status == "new"

    # Raw insert without status proves the database server default exists.
    db_session.execute(
        text("INSERT INTO leads (id, workspace_id) VALUES ('raw-1', 'ws-1')")
    )
    db_session.commit()
    raw_status = db_session.execute(
        text("SELECT status FROM leads WHERE id = 'raw-1'")
    ).scalar_one()
    assert raw_status == "new"


def test_lead_status_check_constraint(db_session) -> None:
    db_session.add(Lead(workspace_id="ws-1", status="not-a-status"))
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

    with pytest.raises(IntegrityError):
        db_session.execute(
            text(
                "INSERT INTO leads (id, workspace_id, status) "
                "VALUES ('raw-2', 'ws-1', 'bogus')"
            )
        )
    db_session.rollback()


def test_scoring_breakdown_in_place_mutation_is_persisted(db_session) -> None:
    lead = Lead(
        workspace_id="ws-1",
        scoring_breakdown={"budget": 20, "fit": 30},
    )
    db_session.add(lead)
    db_session.commit()

    lead.scoring_breakdown["fit"] = 45
    db_session.commit()
    db_session.expire_all()

    reloaded = db_session.scalars(select(Lead).where(Lead.id == lead.id)).one()
    assert reloaded.scoring_breakdown == {"budget": 20, "fit": 45}


def test_agent_state_accepts_canonical_and_support_fields() -> None:
    state: AgentState = {
        "query": "Where is HQ?",
        "user_id": "user-1",
        "workspace_id": "ws-1",
        "conversation_id": "conv-1",
        "selected_agent": "support",
        "confidence": 0.9,
        "handoff_required": False,
        "intent": "support",
        "route": "retrieve",
        "context": "",
        "sources": [],
        "answer": "",
        "retry_count": 0,
    }
    assert state["query"] == "Where is HQ?"
    assert state["intent"] == "support"
