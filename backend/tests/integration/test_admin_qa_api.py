"""Integration tests for Admin-only QA diagnostics API and Chat rate limiting."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import jwt
import pytest
from alembic import command
from alembic.config import Config
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.core.auth import JWTAuthConfig, JWTVerifier
from app.core.config import Settings, clear_settings_cache
from app.database.models import Lead
from app.database.session import get_session_factory, reset_engine
from app.main import create_app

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


@pytest.fixture
def qa_api_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_path = tmp_path / "qa_api.db"
    db_url = f"sqlite:///{db_path}"
    private_pem, public_pem = _rsa_keypair()

    monkeypatch.setenv("DATABASE_URL", db_url)
    clear_settings_cache()
    reset_engine()

    cfg = Config(str(ALEMBIC_INI))
    cfg.set_main_option("script_location", str(ALEMBIC_DIR))
    cfg.set_main_option("sqlalchemy.url", db_url)
    command.upgrade(cfg, "head")

    secret_api_key = "nvapi-SUPER-SECRET-SHOULD-NEVER-LEAK"
    secret_smtp_pw = "smtp-SUPER-SECRET-PW"

    settings = Settings(
        _env_file=None,
        database_url=db_url,
        nvidia_api_key=secret_api_key,
        smtp_host="smtp.external-prod.example",
        smtp_port=587,
        smtp_password=secret_smtp_pw,
        analytics_storage_dir=str(tmp_path / "analytics_uploads"),
        rate_limit_enabled=True,
        rate_limit_window_seconds=60,
        rate_limit_chat_per_window=2,
        auth_jwt_issuer="https://idp.test",
        auth_jwt_audience="maba-api",
        auth_jwt_algorithms="RS256",
        auth_jwt_public_key=public_pem,
    )
    app = create_app(settings=settings, dispose_engine_on_shutdown=True)
    app.state.token_verifier = JWTVerifier(JWTAuthConfig.from_settings(settings))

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

    yield app, make_token, secret_api_key, secret_smtp_pw

    clear_settings_cache()
    reset_engine()


def test_admin_qa_requires_auth_and_admin_role(qa_api_env) -> None:
    app, make_token, _, _ = qa_api_env
    endpoints = [
        ("GET", "/api/v1/admin/qa/principal", None),
        ("GET", "/api/v1/admin/qa/status", None),
        ("POST", "/api/v1/admin/qa/security-checks", None),
        ("POST", "/api/v1/admin/qa/sales/extract-preview", {"query": "hi"}),
        ("GET", "/api/v1/admin/qa/synthetic-datasets", None),
    ]
    with TestClient(app) as client:
        for method, url, body in endpoints:
            res = client.request(method, url, json=body)
            assert res.status_code == 401, f"{method} {url} should require auth"

        for role in ("viewer", "sales_rep", "analyst", "owner"):
            tok = make_token(sub=f"u-{role}", workspace_id="ws-1", roles=[role])
            for method, url, body in endpoints:
                res = client.request(
                    method, url, json=body, headers={"Authorization": f"Bearer {tok}"}
                )
                assert res.status_code == 403, f"{role} should be denied on {url}"


def test_admin_qa_status_exposes_no_secrets_and_flags_external_smtp(qa_api_env) -> None:
    app, make_token, secret_api_key, secret_smtp_pw = qa_api_env
    tok = make_token(sub="admin-1", workspace_id="ws-1", roles=["admin"])

    with TestClient(app) as client:
        resp = client.get(
            "/api/v1/admin/qa/status",
            headers={"Authorization": f"Bearer {tok}"},
        )

    assert resp.status_code == 200
    raw = resp.text
    assert secret_api_key not in raw
    assert secret_smtp_pw not in raw
    data = resp.json()
    assert data["smtp_is_local_sandbox"] is False
    assert data["llm_probe_executed"] is False
    by_key = {c["key"]: c for c in data["components"]}
    assert by_key["database"]["status"] == "operational"
    assert by_key["llm_provider"]["status"] == "not_tested"
    assert by_key["smtp"]["status"] == "warning"
    assert by_key["smtp"]["details"]["is_local_sandbox"] is False


def test_admin_qa_security_checks_and_non_destructive_sales_preview(
    qa_api_env,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app, make_token, _, _ = qa_api_env
    tok = make_token(sub="admin-1", workspace_id="ws-1", roles=["admin"])

    monkeypatch.setattr(
        "app.agents.sales_agent.extraction.generate_response",
        lambda messages: SimpleNamespace(
            content=json.dumps(
                {
                    "contact_name": {"value": "Priya Shah", "evidence": "My name is Priya Shah"},
                    "contact_email": {"value": "priya@acme.example", "evidence": "priya@acme.example"},
                    "contact_phone": None,
                    "company": {"value": "Acme Retail", "evidence": "I work at Acme Retail"},
                    "interest": {"value": "25 laptops", "evidence": "want to buy 25 laptops"},
                    "budget": {"value": "$35,000", "evidence": "budget is $35,000"},
                    "timeline": None,
                }
            )
        ),
    )

    with TestClient(app) as client:
        sec_resp = client.post(
            "/api/v1/admin/qa/security-checks",
            headers={"Authorization": f"Bearer {tok}"},
        )
        assert sec_resp.status_code == 200
        sec = sec_resp.json()
        assert sec["failed"] == 0
        assert sec["errors"] == 0
        assert sec["passed"] == 8

        sales_resp = client.post(
            "/api/v1/admin/qa/sales/extract-preview",
            json={
                "query": (
                    "My name is Priya Shah. I work at Acme Retail. "
                    "Email priya@acme.example. We want to buy 25 laptops and our budget is $35,000."
                )
            },
            headers={"Authorization": f"Bearer {tok}"},
        )
        assert sales_resp.status_code == 200
        sales = sales_resp.json()
        assert sales["persisted"] is False
        assert sales["auto_qualified"] is False
        assert sales["fields"]["contact_name"] == "Priya Shah"
        assert sales["completeness_score"] > 0
        assert sales["qualification_score"] > 0

        fixtures_resp = client.get(
            "/api/v1/admin/qa/synthetic-datasets",
            headers={"Authorization": f"Bearer {tok}"},
        )
        assert fixtures_resp.status_code == 200
        assert len(fixtures_resp.json()["items"]) == 4

    with get_session_factory()() as db:
        lead_count = db.execute(select(func.count(Lead.id))).scalar_one()
    assert lead_count == 0


def test_chat_endpoint_enforces_durable_rate_limit(
    qa_api_env,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app, make_token, _, _ = qa_api_env
    tok = make_token(sub="user-rl", workspace_id="ws-rl", roles=["viewer"])

    monkeypatch.setattr(
        "app.orchestrator.router.generate_response",
        lambda messages: SimpleNamespace(
            content=json.dumps(
                {
                    "selected_agent": "unknown",
                    "confidence": 0.9,
                    "handoff_required": True,
                    "reason": "Greeting",
                }
            )
        ),
    )

    with TestClient(app) as client:
        headers = {"Authorization": f"Bearer {tok}"}
        assert client.post("/api/v1/chat/messages", json={"query": "hi"}, headers=headers).status_code == 200
        assert client.post("/api/v1/chat/messages", json={"query": "hi"}, headers=headers).status_code == 200
        limited = client.post("/api/v1/chat/messages", json={"query": "hi"}, headers=headers)
        assert limited.status_code == 429
        assert "retry-after" in {k.lower() for k in limited.headers.keys()}
