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
    assert "leads" in inspect(engine).get_table_names()

    command.downgrade(config, "base")
    assert "leads" not in inspect(engine).get_table_names()

    command.upgrade(config, "head")
    assert "leads" in inspect(engine).get_table_names()
