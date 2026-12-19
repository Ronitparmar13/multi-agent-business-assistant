from __future__ import annotations

from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError

from app.core.config import clear_settings_cache
from app.database.session import reset_engine

BACKEND_DIR = Path(__file__).resolve().parents[2]
ALEMBIC_INI = BACKEND_DIR / "alembic.ini"
ALEMBIC_DIR = BACKEND_DIR / "alembic"


@pytest.fixture
def migration_db(tmp_path, monkeypatch):
    db_path = tmp_path / "migration_test.db"
    url = f"sqlite:///{db_path}"
    monkeypatch.setenv("DATABASE_URL", url)
    clear_settings_cache()
    reset_engine()

    config = Config(str(ALEMBIC_INI))
    config.set_main_option("script_location", str(ALEMBIC_DIR))
    config.set_main_option("sqlalchemy.url", url)

    engine = create_engine(url, future=True)
    try:
        yield config, engine
    finally:
        engine.dispose()
        clear_settings_cache()
        reset_engine()


def test_upgrade_creates_expected_schema(migration_db) -> None:
    config, engine = migration_db
    command.upgrade(config, "head")

    inspector = inspect(engine)
    assert "leads" in inspector.get_table_names()

    columns = {col["name"]: col for col in inspector.get_columns("leads")}
    assert "workspace_id" in columns
    assert columns["workspace_id"]["type"].length == 64
    assert columns["status"]["nullable"] is False
    default = columns["status"]["default"]
    assert default is not None and "new" in default

    checks = inspector.get_check_constraints("leads")
    assert any(
        check.get("name") == "ck_leads_status_valid"
        and "status" in (check.get("sqltext") or "")
        for check in checks
    )

    indexes = {index["name"] for index in inspector.get_indexes("leads")}
    assert "ix_leads_workspace_id" in indexes
    assert "ix_leads_workspace_email" in indexes
    assert "ix_leads_workspace_status" in indexes


def test_status_default_and_check_constraint_enforced(migration_db) -> None:
    config, engine = migration_db
    command.upgrade(config, "head")

    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO leads (id, workspace_id, status) "
                "VALUES ('lead-valid', 'ws-1', 'qualified')"
            )
        )
        # Omit status to verify the server default.
        conn.execute(
            text("INSERT INTO leads (id, workspace_id) VALUES ('lead-default', 'ws-1')")
        )
        default_status = conn.execute(
            text("SELECT status FROM leads WHERE id = 'lead-default'")
        ).scalar_one()
        assert default_status == "new"

    with pytest.raises(IntegrityError):
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO leads (id, workspace_id, status) "
                    "VALUES ('lead-invalid', 'ws-1', 'bogus')"
                )
            )


def test_downgrade_drops_table_and_upgrade_works_again(migration_db) -> None:
    config, engine = migration_db
    command.upgrade(config, "head")
    tables = set(inspect(engine).get_table_names())
    assert "leads" in tables
    assert "follow_up_drafts" in tables
    assert "audit_logs" in tables
    assert "rate_limit_buckets" in tables
    lead_cols_head = {col["name"] for col in inspect(engine).get_columns("leads")}
    assert "version" in lead_cols_head

    command.downgrade(config, "20251219_0003")
    lead_cols_v3 = {col["name"] for col in inspect(engine).get_columns("leads")}
    assert "version" not in lead_cols_v3

    command.downgrade(config, "20251219_0002")
    tables_v2 = set(inspect(engine).get_table_names())
    assert "follow_up_drafts" in tables_v2
    assert "audit_logs" not in tables_v2
    assert "rate_limit_buckets" not in tables_v2

    command.downgrade(config, "20251216_0001")
    tables_v1 = set(inspect(engine).get_table_names())
    assert "leads" in tables_v1
    assert "follow_up_drafts" not in tables_v1
    lead_cols_v1 = {col["name"] for col in inspect(engine).get_columns("leads")}
    assert "idempotency_key" not in lead_cols_v1

    command.downgrade(config, "base")
    assert "leads" not in inspect(engine).get_table_names()

    command.upgrade(config, "head")
    tables_head = set(inspect(engine).get_table_names())
    assert {"leads", "follow_up_drafts", "audit_logs", "rate_limit_buckets"}.issubset(
        tables_head
    )


def test_follow_up_drafts_schema_and_constraints(migration_db) -> None:
    config, engine = migration_db
    command.upgrade(config, "head")

    inspector = inspect(engine)
    lead_cols = {col["name"] for col in inspector.get_columns("leads")}
    assert "idempotency_key" in lead_cols

    draft_cols = {col["name"]: col for col in inspector.get_columns("follow_up_drafts")}
    assert {
        "id",
        "workspace_id",
        "lead_id",
        "recipient_email",
        "subject",
        "body",
        "status",
        "approved_by",
        "approved_at",
        "sent_at",
        "provider_message_id",
        "sanitized_error",
        "idempotency_key",
        "send_idempotency_key",
        "created_at",
        "updated_at",
    }.issubset(draft_cols)
    assert draft_cols["status"]["nullable"] is False

    indexes = {idx["name"] for idx in inspector.get_indexes("follow_up_drafts")}
    assert "ix_follow_up_drafts_workspace_id" in indexes
    assert "ix_follow_up_drafts_workspace_lead" in indexes
    assert "ix_follow_up_drafts_workspace_status" in indexes

    checks = {chk.get("name") for chk in inspector.get_check_constraints("follow_up_drafts")}
    assert "ck_follow_up_drafts_status_valid" in checks
    assert "ck_follow_up_drafts_sent_has_delivery_proof" in checks

    uniques = {uc.get("name") for uc in inspector.get_unique_constraints("follow_up_drafts")}
    assert "uq_follow_up_drafts_workspace_idempotency" in uniques
    assert "uq_follow_up_drafts_workspace_send_idempotency" in uniques

    # Seed lead + verify draft defaults and DB-level sent proof check constraint.
    with engine.begin() as conn:
        conn.execute(
            text("INSERT INTO leads (id, workspace_id, idempotency_key) VALUES ('l-1', 'ws-1', 'k-1')")
        )
        conn.execute(
            text(
                "INSERT INTO follow_up_drafts (id, workspace_id, lead_id, subject, body, idempotency_key) "
                "VALUES ('d-1', 'ws-1', 'l-1', 'Hello', 'Body text', 'dk-1')"
            )
        )
        default_status = conn.execute(
            text("SELECT status FROM follow_up_drafts WHERE id = 'd-1'")
        ).scalar_one()
        assert default_status == "draft"

    # Cannot mark sent without provider_message_id and sent_at.
    with pytest.raises(IntegrityError):
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO follow_up_drafts (id, workspace_id, lead_id, subject, body, status) "
                    "VALUES ('d-bad-sent', 'ws-1', 'l-1', 'Hello', 'Body text', 'sent')"
                )
            )

    # Cannot insert duplicate lead idempotency_key inside same workspace.
    with pytest.raises(IntegrityError):
        with engine.begin() as conn:
            conn.execute(
                text("INSERT INTO leads (id, workspace_id, idempotency_key) VALUES ('l-2', 'ws-1', 'k-1')")
            )

    # Cannot insert duplicate draft idempotency_key inside same workspace.
    with pytest.raises(IntegrityError):
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO follow_up_drafts (id, workspace_id, lead_id, subject, body, idempotency_key) "
                    "VALUES ('d-dup', 'ws-1', 'l-1', 'Hello', 'Body text', 'dk-1')"
                )
            )
