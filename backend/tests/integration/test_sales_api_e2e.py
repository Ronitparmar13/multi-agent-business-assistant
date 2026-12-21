from __future__ import annotations

import base64
import json
import socketserver
import threading
import time
from pathlib import Path

import jwt
import pytest
from alembic import command
from alembic.config import Config
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
from sqlalchemy.exc import OperationalError

from app.agents.sales_agent.email_provider import (
    EmailSendResult,
    OutboundEmail,
    SMTPConfig,
    SMTPEmailProvider,
)
from app.agents.sales_agent.schemas import LeadExtractionResult, LeadFields
from app.core.auth import JWTAuthConfig, JWTVerifier
from app.core.config import Settings, clear_settings_cache
from app.database.models import AuditLog
from app.database.session import get_session_factory, reset_engine
from app.main import create_app

BACKEND_DIR = Path(__file__).resolve().parents[2]
ALEMBIC_INI = BACKEND_DIR / "alembic.ini"
ALEMBIC_DIR = BACKEND_DIR / "alembic"


class _LoopbackSMTPServer:
    """Minimal RFC 5321 loopback SMTP sandbox capturing raw submitted messages."""

    def __init__(self, *, reject_auth: bool = False) -> None:
        self.messages: list[str] = []
        self.auth_commands: list[str] = []
        self.reject_auth = reject_auth
        outer = self

        class Handler(socketserver.StreamRequestHandler):
            def handle(self) -> None:
                self.wfile.write(b"220 sandbox.local ESMTP ready\r\n")
                self.wfile.flush()
                in_data = False
                data_lines: list[bytes] = []
                while True:
                    line = self.rfile.readline()
                    if not line:
                        break
                    if in_data:
                        if line in (b".\r\n", b".\n"):
                            outer.messages.append(b"".join(data_lines).decode("utf-8", errors="replace"))
                            data_lines.clear()
                            in_data = False
                            self.wfile.write(b"250 2.0.0 queued\r\n")
                            self.wfile.flush()
                        else:
                            data_lines.append(line)
                        continue
                    upper = line.decode("ascii", errors="ignore").strip().upper()
                    if upper.startswith("EHLO") or upper.startswith("HELO"):
                        self.wfile.write(b"250-sandbox.local\r\n250 AUTH PLAIN\r\n")
                    elif upper.startswith("AUTH PLAIN"):
                        outer.auth_commands.append(line.decode("ascii", errors="ignore").strip())
                        if outer.reject_auth:
                            self.wfile.write(b"535 5.7.8 Authentication failed\r\n")
                        else:
                            self.wfile.write(b"235 2.7.0 Authentication successful\r\n")
                    elif upper.startswith("MAIL FROM:") or upper.startswith("RCPT TO:"):
                        self.wfile.write(b"250 2.1.0 OK\r\n")
                    elif upper == "DATA":
                        in_data = True
                        self.wfile.write(b"354 End data with <CR><LF>.<CR><LF>\r\n")
                    elif upper == "QUIT":
                        self.wfile.write(b"221 Bye\r\n")
                        self.wfile.flush()
                        break
                    else:
                        self.wfile.write(b"250 OK\r\n")
                    self.wfile.flush()

        self._server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        self.host, self.port = self._server.server_address
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    def __enter__(self) -> _LoopbackSMTPServer:
        self._thread.start()
        return self

    def __exit__(self, *args) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=2)


@pytest.fixture
def api_env(tmp_path, monkeypatch):
    db_path = tmp_path / "api_e2e.db"
    db_url = f"sqlite:///{db_path}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("NVIDIA_API_KEY", "")
    clear_settings_cache()
    reset_engine()

    cfg = Config(str(ALEMBIC_INI))
    cfg.set_main_option("script_location", str(ALEMBIC_DIR))
    cfg.set_main_option("sqlalchemy.url", db_url)
    command.upgrade(cfg, "head")

    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    priv_pem = private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("utf-8")
    pub_pem = private_key.public_key().public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    ).decode("utf-8")

    settings = Settings(
        database_url=db_url,
        auth_jwt_issuer="https://idp.example.test",
        auth_jwt_audience="maba-sales-api",
        auth_jwt_algorithms="RS256",
        auth_jwt_public_key=pub_pem,
        api_max_request_body_bytes=4096,
        rate_limit_enabled=True,
        rate_limit_window_seconds=60,
        rate_limit_lead_create_per_window=5,
        rate_limit_draft_generate_per_window=5,
        rate_limit_email_send_per_window=5,
        _env_file=None,
    )

    def make_token(
        *,
        sub: str = "rep-1",
        workspace_id: str = "ws-alpha",
        roles: list[str] | None = None,
        iss: str = "https://idp.example.test",
        aud: str = "maba-sales-api",
        exp_offset: int = 300,
    ) -> str:
        now = int(time.time())
        return jwt.encode(
            {
                "sub": sub,
                "workspace_id": workspace_id,
                "roles": ["sales_rep"] if roles is None else roles,
                "iss": iss,
                "aud": aud,
                "iat": now,
                "exp": now + exp_offset,
            },
            priv_pem,
            algorithm="RS256",
        )

    async def fake_extract(query: str) -> LeadExtractionResult:
        if "FAIL_EXTRACT" in query:
            return LeadExtractionResult(status="failed", errors=["Malformed JSON"])
        return LeadExtractionResult(
            status="success",
            fields=LeadFields(
                contact_name="Asha Patel",
                contact_email="asha@example.com",
                contact_phone="+91 98765 43210",
                company="Example Tech",
                interest="bulk earbuds",
                budget="$12,000",
                timeline="Q2 2027",
            ),
            evidence={
                "contact_name": "Asha Patel",
                "contact_email": "asha@example.com",
                "contact_phone": "+91 98765 43210",
                "company": "Example Tech",
                "interest": "bulk earbuds",
                "budget": "$12,000",
                "timeline": "Q2 2027",
            },
        )

    def fake_draft_llm(messages, *, model=None) -> AIMessage:
        return AIMessage(
            content=json.dumps(
                {
                    "subject": "Follow-up on bulk earbuds inquiry",
                    "body": (
                        "Hello Asha Patel,\n\n"
                        "Thank you for reaching out from Example Tech regarding bulk earbuds. "
                        "We noted your $12,000 budget and Q2 2027 timeline."
                    ),
                }
            )
        )

    app = create_app(settings=settings)
    app.state.token_verifier = JWTVerifier(JWTAuthConfig.from_settings(settings))
    app.state.extract_fn = fake_extract
    app.state.draft_llm_fn = fake_draft_llm

    try:
        yield app, make_token, settings
    finally:
        clear_settings_cache()
        reset_engine()


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_full_api_workflow_with_loopback_smtp_sandbox(api_env) -> None:
    app, make_token, _ = api_env
    with _LoopbackSMTPServer() as smtp:
        app.state.email_provider = SMTPEmailProvider(
            SMTPConfig(
                host=smtp.host,
                port=smtp.port,
                username="sandbox-user",
                password="sandbox-password-secret",
                from_email="sales@example.com",
                use_tls=False,
                use_ssl=False,
            )
        )

        client = TestClient(app)
        rep_token = make_token(sub="rep-1", workspace_id="ws-alpha", roles=["sales_rep"])
        approver_token = make_token(sub="mgr-1", workspace_id="ws-alpha", roles=["admin"])
        viewer_token = make_token(sub="view-1", workspace_id="ws-alpha", roles=["viewer"])
        other_ws_token = make_token(sub="other-1", workspace_id="ws-beta", roles=["admin"])

        # Health checks
        assert client.get("/health/live").status_code == 200
        assert client.get("/health/ready").status_code == 200

        # 1. Authenticate Sales Rep
        me = client.get("/api/v1/sales/me", headers=_auth(rep_token))
        assert me.status_code == 200
        assert me.headers["X-Content-Type-Options"] == "nosniff"
        assert me.headers["Cache-Control"] == "no-store"
        assert me.json()["workspace_id"] == "ws-alpha"
        assert me.json()["can_approve_and_send"] is True

        # Reject extra-field injection attempts
        injected = client.post(
            "/api/v1/sales/leads",
            headers=_auth(rep_token),
            json={"query": "hello", "workspace_id": "ws-beta", "trusted": True},
        )
        assert injected.status_code == 422

        # 2. Create lead + idempotent duplicate
        create_res = client.post(
            "/api/v1/sales/leads",
            headers=_auth(rep_token),
            json={
                "query": "Hi I am Asha Patel from Example Tech, email asha@example.com",
                "source": "web_chat",
                "idempotency_key": "e2e-lead-1",
            },
        )
        assert create_res.status_code == 201
        lead_data = create_res.json()["lead"]
        lead_id = lead_data["id"]
        assert lead_data["status"] == "new"
        assert lead_data["completeness_score"] == 100.0
        assert lead_data["qualification_score"] == 100.0
        assert "not a conversion probability" in lead_data["scoring_disclaimer"].lower()

        dup_res = client.post(
            "/api/v1/sales/leads",
            headers=_auth(rep_token),
            json={
                "query": "duplicate call",
                "idempotency_key": "e2e-lead-1",
            },
        )
        assert dup_res.status_code == 200
        assert dup_res.json()["outcome"] == "duplicate"
        assert dup_res.json()["lead"]["id"] == lead_id

        # 3. Search, filter, retrieve, and cross-workspace isolation
        listed = client.get(
            "/api/v1/sales/leads?search=Example&status=new&limit=10&offset=0",
            headers=_auth(viewer_token),
        )
        assert listed.status_code == 200
        assert listed.json()["total"] == 1
        assert client.get(f"/api/v1/sales/leads/{lead_id}", headers=_auth(other_ws_token)).status_code == 404

        # Viewer cannot update or create
        assert client.patch(
            f"/api/v1/sales/leads/{lead_id}",
            headers=_auth(viewer_token),
            json={"status": "contacted"},
        ).status_code == 403

        # 4. Generate, edit, submit, approve (distinct approver), send via loopback SMTP
        draft_res = client.post(
            f"/api/v1/sales/leads/{lead_id}/follow-up-drafts",
            headers=_auth(rep_token),
            json={"idempotency_key": "e2e-draft-1"},
        )
        assert draft_res.status_code == 201
        draft_id = draft_res.json()["draft"]["id"]
        assert draft_res.json()["draft"]["status"] == "draft"

        edit_res = client.patch(
            f"/api/v1/sales/follow-up-drafts/{draft_id}",
            headers=_auth(rep_token),
            json={"subject": "Following up on Example Tech inquiry"},
        )
        assert edit_res.status_code == 200

        sub_res = client.post(
            f"/api/v1/sales/follow-up-drafts/{draft_id}/submit",
            headers=_auth(rep_token),
        )
        assert sub_res.status_code == 200
        assert sub_res.json()["draft"]["status"] == "pending_approval"

        # Viewer & cross-workspace cannot approve
        assert client.post(
            f"/api/v1/sales/follow-up-drafts/{draft_id}/approve",
            headers=_auth(viewer_token),
        ).status_code == 403
        assert client.post(
            f"/api/v1/sales/follow-up-drafts/{draft_id}/approve",
            headers=_auth(other_ws_token),
        ).status_code == 404

        approve_res = client.post(
            f"/api/v1/sales/follow-up-drafts/{draft_id}/approve",
            headers=_auth(approver_token),
        )
        assert approve_res.status_code == 200
        assert approve_res.json()["draft"]["approved_by"] == "mgr-1"

        send_res = client.post(
            f"/api/v1/sales/follow-up-drafts/{draft_id}/send",
            headers=_auth(approver_token),
            json={"idempotency_key": "e2e-send-1"},
        )
        assert send_res.status_code == 200
        send_body = send_res.json()
        assert send_body["outcome"] == "sent"
        assert send_body["provider_called"] is True
        assert send_body["provider_message_id"]
        assert len(smtp.messages) == 1
        assert "Following up on Example Tech inquiry" in smtp.messages[0]
        assert smtp.auth_commands
        expected_auth = base64.b64encode(b"\x00sandbox-user\x00sandbox-password-secret").decode()
        assert expected_auth in smtp.auth_commands[0]

        # Duplicate send blocked
        dup_send = client.post(
            f"/api/v1/sales/follow-up-drafts/{draft_id}/send",
            headers=_auth(approver_token),
            json={"idempotency_key": "e2e-send-1"},
        )
        assert dup_send.status_code == 200
        assert dup_send.json()["outcome"] == "already_sent"
        assert dup_send.json()["provider_called"] is False
        assert len(smtp.messages) == 1

        # Delivery status endpoint
        delivery = client.get(
            f"/api/v1/sales/follow-up-drafts/{draft_id}/delivery-status",
            headers=_auth(viewer_token),
        )
        assert delivery.status_code == 200
        assert delivery.json()["status"] == "sent"
        assert delivery.json()["can_send"] is False

        # Audit records persisted without secrets/bodies/tokens
        session = get_session_factory()()
        try:
            logs = session.query(AuditLog).all()
            actions = {entry.action for entry in logs}
            assert {
                "sales.lead.create",
                "sales.lead.update",
                "sales.draft.generate",
                "sales.draft.edit",
                "sales.draft.submit",
                "sales.draft.approve",
                "sales.draft.send",
            }.issubset(actions)
            serialized = json.dumps([entry.details for entry in logs])
            assert "sandbox-password-secret" not in serialized
            assert rep_token not in serialized
        finally:
            session.close()


def test_api_security_auth_failures_rate_limits_smtp_failure_and_body_cap(
    api_env,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app, make_token, _ = api_env
    client = TestClient(app)

    # Missing, malformed, expired, wrong issuer/audience JWTs -> 401
    assert client.get("/api/v1/sales/me").status_code == 401
    assert client.get("/api/v1/sales/me", headers=_auth("bad.token.val")).status_code == 401
    assert client.get("/api/v1/sales/me", headers=_auth(make_token(exp_offset=-60))).status_code == 401
    assert client.get("/api/v1/sales/me", headers=_auth(make_token(iss="https://wrong"))).status_code == 401
    assert client.get("/api/v1/sales/me", headers=_auth(make_token(aud="wrong"))).status_code == 401

    rep_token = make_token(sub="rate-user", workspace_id="ws-rate", roles=["sales_rep"])

    # Oversized body -> 413
    oversized = client.post(
        "/api/v1/sales/leads",
        headers=_auth(rep_token),
        content=json.dumps({"query": "x" * 5000}),
    )
    assert oversized.status_code == 413

    # Rejected extraction -> 422 without false success
    rejected = client.post(
        "/api/v1/sales/leads",
        headers=_auth(rep_token),
        json={"query": "FAIL_EXTRACT please"},
    )
    assert rejected.status_code == 422
    assert rejected.json()["outcome"] == "rejected"

    # Durable DB-backed rate limit: limit=5 per window (1 consumed above, 4 more allowed, 6th -> 429)
    for _ in range(4):
        resp = client.post(
            "/api/v1/sales/leads",
            headers=_auth(rep_token),
            json={"query": "valid lead query"},
        )
        assert resp.status_code == 201
    limited = client.post(
        "/api/v1/sales/leads",
        headers=_auth(rep_token),
        json={"query": "one too many"},
    )
    assert limited.status_code == 429
    assert int(limited.headers["Retry-After"]) >= 1

    # SMTP auth failure -> 502, draft persisted as 'failed', secret redacted
    with _LoopbackSMTPServer(reject_auth=True) as smtp:
        app.state.email_provider = SMTPEmailProvider(
            SMTPConfig(
                host=smtp.host,
                port=smtp.port,
                username="sandbox-user",
                password="very-secret-smtp-password",
                from_email="sales@example.com",
                use_tls=False,
                use_ssl=False,
            )
        )
        lead_tok = make_token(sub="smtp-user", workspace_id="ws-smtp", roles=["sales_rep"])
        lead_id = client.post(
            "/api/v1/sales/leads",
            headers=_auth(lead_tok),
            json={"query": "Asha Patel"},
        ).json()["lead"]["id"]
        draft_id = client.post(
            f"/api/v1/sales/leads/{lead_id}/follow-up-drafts",
            headers=_auth(lead_tok),
            json={},
        ).json()["draft"]["id"]
        client.post(f"/api/v1/sales/follow-up-drafts/{draft_id}/submit", headers=_auth(lead_tok))
        client.post(f"/api/v1/sales/follow-up-drafts/{draft_id}/approve", headers=_auth(lead_tok))

        failed_send = client.post(
            f"/api/v1/sales/follow-up-drafts/{draft_id}/send",
            headers=_auth(lead_tok),
            json={},
        )
        assert failed_send.status_code == 502
        body = failed_send.json()
        assert body["outcome"] == "failed"
        assert body["draft"]["status"] == "failed"
        assert "authentication failed" in (body["sanitized_error"] or "").lower()
        assert "very-secret-smtp-password" not in (body["sanitized_error"] or "")


def test_unconfigured_auth_and_database_outage_fail_closed(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'empty.db'}")
    clear_settings_cache()
    reset_engine()
    unconfigured = Settings(
        database_url=f"sqlite:///{tmp_path / 'empty.db'}",
        auth_jwt_issuer="",
        auth_jwt_audience="",
        _env_file=None,
    )
    app = create_app(settings=unconfigured)
    client = TestClient(app)
    resp = client.get("/api/v1/sales/me", headers=_auth("some.jwt.token"))
    assert resp.status_code == 503

    # Simulate DB outage on /health/ready
    from app import main as app_main

    class BrokenEngine:
        def connect(self):
            raise OperationalError("SELECT 1", {}, Exception("down"))

    monkeypatch.setattr(app_main, "get_engine", lambda: BrokenEngine())
    ready = client.get("/health/ready")
    assert ready.status_code == 503
    assert ready.json()["database"] == "error"
    clear_settings_cache()
    reset_engine()
