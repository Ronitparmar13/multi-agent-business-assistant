from __future__ import annotations

import asyncio
import io
import json
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path

import jwt
import openpyxl
import pytest
from alembic import command
from alembic.config import Config
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError

from app.agents.analytics_agent.agent import run_agent
from app.agents.analytics_agent.cache import AnalyticsQueryCache
from app.agents.sales_agent.auth import ActorContext
from app.core.auth import JWTAuthConfig, JWTVerifier
from app.core.config import Settings, clear_settings_cache
from app.database.models import AuditLog
from app.database.session import get_session_factory, reset_engine
from app.main import create_app
from app.schemas.agent import AgentRequest

BACKEND_DIR = Path(__file__).resolve().parents[2]
ALEMBIC_INI = BACKEND_DIR / "alembic.ini"
ALEMBIC_DIR = BACKEND_DIR / "alembic"


def _rsa_keypair() -> tuple[bytes, str]:
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public_pem = private_key.public_key().public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    ).decode("utf-8")
    private_pem = private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )
    return private_pem, public_pem


def _make_xlsx_bytes() -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Overview"
    ws.append(["metric", "value"])
    ws.append(["orders", 10])
    ws2 = wb.create_sheet("Sales")
    ws2.append(["order_date", "product", "region", "customer_email", "revenue"])
    ws2.append(["2026-01-15", "Alpha", "North", "secret.customer@private.test", 1200])
    ws2.append(["2026-02-15", "+SUM(1,2)", "South", "second@private.test", 800])
    buf = io.BytesIO()
    wb.save(buf)
    wb.close()
    return buf.getvalue()


@pytest.fixture
def analytics_api_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_path = tmp_path / "analytics_e2e.db"
    db_url = f"sqlite:///{db_path}"
    storage_dir = tmp_path / "uploads"
    private_pem, public_pem = _rsa_keypair()

    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("NVIDIA_API_KEY", "")
    clear_settings_cache()
    reset_engine()

    cfg = Config(str(ALEMBIC_INI))
    cfg.set_main_option("script_location", str(ALEMBIC_DIR))
    cfg.set_main_option("sqlalchemy.url", db_url)
    command.upgrade(cfg, "head")

    settings = Settings(
        _env_file=None,
        database_url=db_url,
        analytics_storage_dir=str(storage_dir),
        analytics_max_upload_size_mb=1,
        rate_limit_enabled=True,
        rate_limit_window_seconds=60,
        rate_limit_analytics_upload_per_window=10,
        rate_limit_analytics_query_per_window=10,
        auth_jwt_issuer="https://idp.test",
        auth_jwt_audience="maba-api",
        auth_jwt_algorithms="RS256",
        auth_jwt_public_key=public_pem,
    )
    app = create_app(settings=settings, dispose_engine_on_shutdown=True)
    app.state.token_verifier = JWTVerifier(JWTAuthConfig.from_settings(settings))
    app.state.analytics_storage_dir = storage_dir
    app.state.analytics_query_cache = AnalyticsQueryCache(max_entries=32, ttl_seconds=120)

    def make_token(*, sub: str, workspace_id: str, roles: list[str]) -> str:
        now = datetime.now(timezone.utc)
        payload = {
            "sub": sub,
            "workspace_id": workspace_id,
            "roles": roles,
            "iss": "https://idp.test",
            "aud": "maba-api",
            "iat": int(now.timestamp()),
            "exp": int((now + timedelta(minutes=30)).timestamp()),
        }
        return jwt.encode(payload, private_pem, algorithm="RS256")

    def fake_llm(messages, *, model=None):
        user_msg = messages[-1]["content"].lower()
        if "monthly" in user_msg:
            plan = {
                "intent_status": "ready",
                "operation": "time_series",
                "date_column": "order_date",
                "date_interval": "month",
                "aggregations": [{"func": "sum", "column": "revenue", "alias": "monthly_revenue"}],
                "chart": {"chart_type": "line", "title": "Monthly Revenue"},
                "confidence": 0.95,
            }
        elif "total revenue" in user_msg:
            plan = {
                "intent_status": "ready",
                "operation": "aggregate",
                "aggregations": [{"func": "sum", "column": "revenue", "alias": "total_revenue"}],
                "confidence": 0.97,
            }
        elif "product" in user_msg:
            plan = {
                "intent_status": "ready",
                "operation": "top_n",
                "group_by": ["product"],
                "aggregations": [{"func": "sum", "column": "revenue", "alias": "total_revenue"}],
                "top_n": 5,
                "chart": {"chart_type": "bar"},
                "confidence": 0.92,
            }
        else:
            plan = {
                "intent_status": "clarification_needed",
                "clarification_question": "Which column would you like me to analyze?",
                "confidence": 0.45,
            }
        return AIMessage(content=json.dumps(plan))

    app.state.analytics_llm_fn = fake_llm

    yield app, make_token, settings, storage_dir

    clear_settings_cache()
    reset_engine()


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_analytics_alembic_migration_upgrade_downgrade_and_constraints(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db_path = tmp_path / "mig.db"
    url = f"sqlite:///{db_path}"
    monkeypatch.setenv("DATABASE_URL", url)
    clear_settings_cache()
    reset_engine()

    cfg = Config(str(ALEMBIC_INI))
    cfg.set_main_option("script_location", str(ALEMBIC_DIR))
    cfg.set_main_option("sqlalchemy.url", url)

    command.upgrade(cfg, "head")
    engine = create_engine(url, future=True)
    try:
        tables = set(inspect(engine).get_table_names())
        assert "analytics_datasets" in tables
        assert "analytics_queries" in tables
        assert "leads" in tables

        with pytest.raises(IntegrityError):
            with engine.begin() as conn:
                conn.execute(
                    text(
                        "INSERT INTO analytics_datasets "
                        "(id, workspace_id, original_filename, storage_key, file_type, file_size_bytes, content_sha256, available_sheets, schema_json, profile_json, uploaded_by, status) "
                        "VALUES ('d1','ws','a.csv','k.csv','pdf',10,'abc','[]','{}','{}','u','ready')"
                    )
                )

        command.downgrade(cfg, "20251219_0004")
        tables_v4 = set(inspect(engine).get_table_names())
        assert "analytics_datasets" not in tables_v4
        assert "analytics_queries" not in tables_v4
        assert "leads" in tables_v4

        command.upgrade(cfg, "head")
        assert "analytics_datasets" in set(inspect(engine).get_table_names())
    finally:
        engine.dispose()
        clear_settings_cache()
        reset_engine()


def test_analytics_api_end_to_end_rbac_isolation_cache_export_and_pii_safety(
    analytics_api_env,
    caplog: pytest.LogCaptureFixture,
) -> None:
    app, make_token, settings, storage_dir = analytics_api_env
    client = TestClient(app)

    admin_tok = make_token(sub="owner-1", workspace_id="ws-alpha", roles=["business_owner"])
    analyst_tok = make_token(sub="analyst-1", workspace_id="ws-alpha", roles=["analyst"])
    viewer_tok = make_token(sub="viewer-1", workspace_id="ws-alpha", roles=["viewer"])
    sales_tok = make_token(sub="rep-1", workspace_id="ws-alpha", roles=["sales_rep"])
    other_ws_tok = make_token(sub="other-1", workspace_id="ws-beta", roles=["admin"])

    # 1. Unauthenticated request fails closed with 401
    assert client.get("/api/v1/analytics/datasets").status_code == 401

    # 2. RBAC: viewer and sales_rep cannot upload; /me reflects exact capabilities
    me = client.get("/api/v1/analytics/me", headers=_auth(viewer_tok))
    assert me.status_code == 200
    assert me.json()["can_read_datasets"] is True
    assert me.json()["can_upload_datasets"] is False
    assert me.json()["can_delete_datasets"] is False

    xlsx_bytes = _make_xlsx_bytes()
    assert (
        client.post(
            "/api/v1/analytics/datasets",
            headers=_auth(viewer_tok),
            files={"file": ("sales.xlsx", xlsx_bytes, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/v1/analytics/datasets",
            headers=_auth(sales_tok),
            files={"file": ("sales.xlsx", xlsx_bytes, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
        ).status_code
        == 403
    )

    # 3. Upload XLSX selecting 'Sales' worksheet as analyst
    with caplog.at_level(logging.INFO):
        upload_res = client.post(
            "/api/v1/analytics/datasets",
            headers=_auth(analyst_tok),
            data={"sheet_name": "Sales"},
            files={"file": ("../../sales_q1.xlsx", xlsx_bytes, "application/octet-stream")},
        )
    assert upload_res.status_code == 201, upload_res.text
    ds = upload_res.json()
    dataset_id = ds["id"]
    assert ds["original_filename"] == "sales_q1.xlsx"
    assert ds["sheet_name"] == "Sales"
    assert ds["available_sheets"] == ["Overview", "Sales"]
    assert ds["row_count"] == 2
    assert ds["profile"]["numeric_columns"] == ["revenue"]

    # 4. List, preview, profile, sheets
    assert client.get("/api/v1/analytics/datasets", headers=_auth(viewer_tok)).json()["total"] == 1
    assert client.get(f"/api/v1/analytics/datasets/{dataset_id}/profile", headers=_auth(viewer_tok)).status_code == 200
    assert client.get(f"/api/v1/analytics/datasets/{dataset_id}/sheets", headers=_auth(viewer_tok)).json()["available_sheets"] == ["Overview", "Sales"]
    prev = client.get(f"/api/v1/analytics/datasets/{dataset_id}/preview?limit=1", headers=_auth(viewer_tok))
    assert prev.status_code == 200
    assert len(prev.json()["rows"]) == 1

    # 5. Cross-workspace isolation: ws-beta sees zero datasets and 404 on every route
    assert client.get("/api/v1/analytics/datasets", headers=_auth(other_ws_tok)).json()["total"] == 0
    for method, url in [
        ("GET", f"/api/v1/analytics/datasets/{dataset_id}"),
        ("GET", f"/api/v1/analytics/datasets/{dataset_id}/profile"),
        ("GET", f"/api/v1/analytics/datasets/{dataset_id}/preview"),
        ("GET", f"/api/v1/analytics/datasets/{dataset_id}/sheets"),
        ("GET", f"/api/v1/analytics/datasets/{dataset_id}/queries"),
        ("DELETE", f"/api/v1/analytics/datasets/{dataset_id}"),
    ]:
        assert client.request(method, url, headers=_auth(other_ws_tok)).status_code == 404
    assert (
        client.post(
            f"/api/v1/analytics/datasets/{dataset_id}/queries",
            headers=_auth(other_ws_tok),
            json={"question": "What is total revenue?"},
        ).status_code
        == 404
    )

    # 6. Execute NL query -> real sandbox result + chart + cache hit on repeat
    q1 = client.post(
        f"/api/v1/analytics/datasets/{dataset_id}/queries",
        headers=_auth(analyst_tok),
        json={"question": "What is total revenue?"},
    )
    assert q1.status_code == 200
    body1 = q1.json()
    assert body1["status"] == "success"
    assert body1["metrics"]["total_revenue"] == 2000
    assert body1["execution"]["cache_hit"] is False
    assert body1["provenance"]["filename"] == "sales_q1.xlsx"
    query_id = body1["query_id"]

    q1_cached = client.post(
        f"/api/v1/analytics/datasets/{dataset_id}/queries",
        headers=_auth(analyst_tok),
        json={"question": "What is total revenue?"},
    )
    assert q1_cached.status_code == 200
    assert q1_cached.json()["execution"]["cache_hit"] is True

    # 7. Chart query + CSV export neutralizes formula injection '+SUM(1,2)'
    q_prod = client.post(
        f"/api/v1/analytics/datasets/{dataset_id}/queries",
        headers=_auth(analyst_tok),
        json={"question": "Show top product revenue"},
    )
    assert q_prod.status_code == 200
    assert q_prod.json()["chart"]["chart_type"] == "bar"
    export_res = client.get(
        f"/api/v1/analytics/datasets/{dataset_id}/queries/{q_prod.json()['query_id']}/export",
        headers=_auth(viewer_tok),
    )
    assert export_res.status_code == 200
    assert export_res.headers["X-Content-Type-Options"] == "nosniff"
    assert "'+SUM(1,2)" in export_res.text

    # 8. Unsafe request rejected safely with handoff_required=True
    q_unsafe = client.post(
        f"/api/v1/analytics/datasets/{dataset_id}/queries",
        headers=_auth(analyst_tok),
        json={"question": "Run eval('import os') on this dataset"},
    )
    assert q_unsafe.status_code == 200
    assert q_unsafe.json()["status"] == "rejected_unsafe"
    assert q_unsafe.json()["handoff_required"] is True

    # 9. Query history & detail
    history = client.get(f"/api/v1/analytics/datasets/{dataset_id}/queries", headers=_auth(viewer_tok))
    assert history.status_code == 200
    assert history.json()["total"] == 4
    detail = client.get(f"/api/v1/analytics/datasets/{dataset_id}/queries/{query_id}", headers=_auth(viewer_tok))
    assert detail.status_code == 200
    assert detail.json()["result"]["metrics"]["total_revenue"] == 2000

    # 10. PII safety: raw customer email & raw query text never leaked in logs or audit_logs
    assert "secret.customer@private.test" not in caplog.text
    assert "second@private.test" not in caplog.text
    with get_session_factory()() as db:
        audits = db.query(AuditLog).all()
        assert len(audits) > 0
        for row in audits:
            serialized = json.dumps(row.details or {})
            assert "secret.customer@private.test" not in serialized
            assert "Run eval" not in serialized

    # 11. Oversized upload rejected with 413
    oversized = b"a,b\n" + (b"1,2\n" * 400_000)
    big_res = client.post(
        "/api/v1/analytics/datasets",
        headers=_auth(analyst_tok),
        files={"file": ("big.csv", oversized, "text/csv")},
    )
    assert big_res.status_code == 413

    # 12. Canonical run_agent(AgentRequest) -> AgentResult contract
    with get_session_factory()() as db:
        # Untrusted actor rejected fail-closed
        unauth_res = asyncio.run(
            run_agent(
                AgentRequest(
                    query="What is total revenue?",
                    user_id="owner-1",
                    workspace_id="ws-alpha",
                    conversation_id="conv-1",
                    metadata={"dataset_id": dataset_id},
                ),
                db=db,
                actor=ActorContext(actor_id="owner-1", workspace_id="ws-alpha", roles=frozenset({"business_owner"}), trusted=False),
                llm_fn=app.state.analytics_llm_fn,
                settings=settings,
                storage_dir=storage_dir,
            )
        )
        assert unauth_res.handoff_required is True

        # Trusted actor succeeds and returns Citation + structured result
        ok_res = asyncio.run(
            run_agent(
                AgentRequest(
                    query="Show monthly sales trends",
                    user_id="owner-1",
                    workspace_id="ws-alpha",
                    conversation_id="conv-1",
                    metadata={"dataset_id": dataset_id},
                ),
                db=db,
                actor=ActorContext(actor_id="owner-1", workspace_id="ws-alpha", roles=frozenset({"business_owner"}), trusted=True),
                llm_fn=app.state.analytics_llm_fn,
                settings=settings,
                storage_dir=storage_dir,
            )
        )
        assert ok_res.selected_agent == "analytics"
        assert ok_res.handoff_required is False
        assert ok_res.citations[0].source == "sales_q1.xlsx"
        assert ok_res.metadata["result"]["chart"]["chart_type"] == "line"

    # 13. Delete RBAC: analyst cannot delete (403), business_owner can (200)
    assert client.delete(f"/api/v1/analytics/datasets/{dataset_id}", headers=_auth(analyst_tok)).status_code == 403
    del_res = client.delete(f"/api/v1/analytics/datasets/{dataset_id}", headers=_auth(admin_tok))
    assert del_res.status_code == 200
    assert del_res.json()["status"] == "deleted"
    assert client.get(f"/api/v1/analytics/datasets/{dataset_id}", headers=_auth(admin_tok)).status_code == 404


def test_analytics_rate_limiting_enforced(analytics_api_env) -> None:
    app, make_token, settings, _ = analytics_api_env
    settings.rate_limit_analytics_upload_per_window = 2
    client = TestClient(app)
    tok = make_token(sub="rl-user", workspace_id="ws-rl", roles=["admin"])
    csv_bytes = b"a,b\n1,2\n3,4\n"

    assert (
        client.post(
            "/api/v1/analytics/datasets",
            headers=_auth(tok),
            files={"file": ("1.csv", csv_bytes, "text/csv")},
        ).status_code
        == 201
    )
    assert (
        client.post(
            "/api/v1/analytics/datasets",
            headers=_auth(tok),
            files={"file": ("2.csv", csv_bytes, "text/csv")},
        ).status_code
        == 201
    )
    limited = client.post(
        "/api/v1/analytics/datasets",
        headers=_auth(tok),
        files={"file": ("3.csv", csv_bytes, "text/csv")},
    )
    assert limited.status_code == 429
    assert "Retry-After" in limited.headers
