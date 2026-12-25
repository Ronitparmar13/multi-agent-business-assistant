from __future__ import annotations

import pytest
from sqlalchemy import event, func, select

from app.database.lead_repository import (
    MAX_WORKSPACE_ID_LENGTH,
    create_lead,
    get_lead,
    list_leads,
    update_lead,
)
from app.database.models import Lead


def test_create_assigns_workspace_and_respects_transaction_ownership(db_session) -> None:
    lead = create_lead(
        db_session,
        workspace_id="ws-a",
        contact_name="Asha",
        contact_email="asha@example.com",
    )
    assert lead.workspace_id == "ws-a"
    assert lead.status == "new"

    # The repository must not commit on its own.
    db_session.rollback()
    count = db_session.scalar(select(func.count()).select_from(Lead))
    assert count == 0


def test_cross_workspace_read_is_blocked(db_session) -> None:
    lead_a = create_lead(db_session, workspace_id="ws-a", contact_name="Lead A")
    create_lead(db_session, workspace_id="ws-b", contact_name="Lead B")
    db_session.commit()

    assert get_lead(db_session, workspace_id="ws-a", lead_id=lead_a.id) is not None
    assert get_lead(db_session, workspace_id="ws-b", lead_id=lead_a.id) is None


def test_update_within_workspace_succeeds(db_session) -> None:
    lead_a = create_lead(db_session, workspace_id="ws-a", contact_name="Lead A")
    db_session.commit()

    updated = update_lead(
        db_session,
        workspace_id="ws-a",
        lead_id=lead_a.id,
        contact_name="Updated A",
        status="qualified",
    )
    assert updated is not None
    assert updated.contact_name == "Updated A"
    assert updated.status == "qualified"
    db_session.commit()

    stored = get_lead(db_session, workspace_id="ws-a", lead_id=lead_a.id)
    assert stored is not None
    assert stored.contact_name == "Updated A"
    assert stored.status == "qualified"


def test_cross_workspace_update_returns_none_and_leaves_record_unchanged(
    db_session,
) -> None:
    lead_a = create_lead(db_session, workspace_id="ws-a", contact_name="Lead A")
    db_session.commit()

    result = update_lead(
        db_session,
        workspace_id="ws-b",
        lead_id=lead_a.id,
        contact_name="Hacked",
        status="converted",
    )
    assert result is None
    db_session.commit()

    db_session.expire_all()
    stored = get_lead(db_session, workspace_id="ws-a", lead_id=lead_a.id)
    assert stored is not None
    assert stored.contact_name == "Lead A"
    assert stored.status == "new"


def test_update_sql_statement_filters_by_id_and_workspace_id(db_session) -> None:
    lead_a = create_lead(db_session, workspace_id="ws-a", contact_name="Lead A")
    db_session.commit()

    statements: list[tuple[str, object]] = []

    def capture(conn, cursor, statement, parameters, context, executemany):
        statements.append((statement, parameters))

    engine = db_session.get_bind()
    event.listen(engine, "before_cursor_execute", capture)
    try:
        update_lead(
            db_session,
            workspace_id="ws-a",
            lead_id=lead_a.id,
            contact_name="Scoped",
        )
    finally:
        event.remove(engine, "before_cursor_execute", capture)

    updates = [
        (sql, params)
        for sql, params in statements
        if sql.lstrip().upper().startswith("UPDATE")
    ]
    assert updates, "no UPDATE statement was executed"
    sql, params = updates[0]
    lowered = sql.lower()
    assert "update leads" in lowered
    assert "where" in lowered
    assert "leads.id" in lowered
    assert "leads.workspace_id" in lowered
    assert lead_a.id in tuple(params)
    assert "ws-a" in tuple(params)


def test_update_refreshes_loaded_session_object(db_session) -> None:
    lead_a = create_lead(db_session, workspace_id="ws-a", contact_name="Before")
    db_session.commit()

    # Load the object into the session identity map before the update.
    loaded = get_lead(db_session, workspace_id="ws-a", lead_id=lead_a.id)
    assert loaded is not None

    update_lead(
        db_session,
        workspace_id="ws-a",
        lead_id=lead_a.id,
        contact_name="After",
    )
    assert loaded.contact_name == "After"


def test_update_preserves_caller_transaction_ownership(db_session) -> None:
    lead_a = create_lead(db_session, workspace_id="ws-a", contact_name="Before")
    db_session.commit()

    update_lead(
        db_session,
        workspace_id="ws-a",
        lead_id=lead_a.id,
        contact_name="After",
    )
    # The repository must not commit on its own.
    db_session.rollback()

    db_session.expire_all()
    stored = get_lead(db_session, workspace_id="ws-a", lead_id=lead_a.id)
    assert stored is not None
    assert stored.contact_name == "Before"


def test_list_is_scoped_to_workspace(db_session) -> None:
    create_lead(db_session, workspace_id="ws-a", contact_name="A1", status="new")
    create_lead(db_session, workspace_id="ws-a", contact_name="A2", status="qualified")
    create_lead(db_session, workspace_id="ws-b", contact_name="B1", status="new")
    db_session.commit()

    all_a = list_leads(db_session, workspace_id="ws-a")
    assert {lead.contact_name for lead in all_a} == {"A1", "A2"}

    qualified_a = list_leads(db_session, workspace_id="ws-a", status="qualified")
    assert [lead.contact_name for lead in qualified_a] == ["A2"]

    all_b = list_leads(db_session, workspace_id="ws-b")
    assert [lead.contact_name for lead in all_b] == ["B1"]


def test_blank_workspace_id_is_rejected(db_session) -> None:
    lead = create_lead(db_session, workspace_id="ws-a")
    db_session.commit()

    for bad in ("", "   ", "\t\n"):
        with pytest.raises(ValueError):
            create_lead(db_session, workspace_id=bad)
        with pytest.raises(ValueError):
            get_lead(db_session, workspace_id=bad, lead_id=lead.id)
        with pytest.raises(ValueError):
            list_leads(db_session, workspace_id=bad)
        with pytest.raises(ValueError):
            update_lead(db_session, workspace_id=bad, lead_id=lead.id, contact_name="X")


def test_workspace_id_length_boundaries(db_session) -> None:
    one_char = "w"
    max_chars = "w" * MAX_WORKSPACE_ID_LENGTH
    too_long = "w" * (MAX_WORKSPACE_ID_LENGTH + 1)

    lead_one = create_lead(db_session, workspace_id=one_char)
    lead_max = create_lead(db_session, workspace_id=max_chars)
    db_session.commit()
    assert lead_one.workspace_id == one_char
    assert lead_max.workspace_id == max_chars

    with pytest.raises(ValueError):
        create_lead(db_session, workspace_id=too_long)
    with pytest.raises(ValueError):
        get_lead(db_session, workspace_id=too_long, lead_id=lead_one.id)
    with pytest.raises(ValueError):
        list_leads(db_session, workspace_id=too_long)
    with pytest.raises(ValueError):
        update_lead(
            db_session,
            workspace_id=too_long,
            lead_id=lead_one.id,
            contact_name="X",
        )

    # Surrounding whitespace is stripped before length checks and storage.
    padded = create_lead(db_session, workspace_id="  ws-padded  ")
    assert padded.workspace_id == "ws-padded"


def test_protected_fields_are_rejected(db_session) -> None:
    lead = create_lead(db_session, workspace_id="ws-a")
    db_session.commit()

    with pytest.raises(ValueError):
        update_lead(
            db_session,
            workspace_id="ws-a",
            lead_id=lead.id,
            changes={"workspace_id": "ws-b"},
        )
    with pytest.raises(ValueError):
        update_lead(
            db_session,
            workspace_id="ws-a",
            lead_id=lead.id,
            changes={"id": "other-id"},
        )
    with pytest.raises(ValueError):
        update_lead(
            db_session,
            workspace_id="ws-a",
            lead_id=lead.id,
            **{"id": "other-id"},
        )


def test_invalid_status_and_duplicate_fields_are_rejected(db_session) -> None:
    with pytest.raises(ValueError):
        create_lead(db_session, workspace_id="ws-a", status="bogus")

    lead = create_lead(db_session, workspace_id="ws-a")
    db_session.commit()

    with pytest.raises(ValueError):
        update_lead(
            db_session,
            workspace_id="ws-a",
            lead_id=lead.id,
            status="bogus",
        )
    with pytest.raises(ValueError):
        update_lead(
            db_session,
            workspace_id="ws-a",
            lead_id=lead.id,
            changes={"contact_name": "One"},
            contact_name="Two",
        )
