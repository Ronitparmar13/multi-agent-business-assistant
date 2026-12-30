"""Integration tests for Google OAuth PKCE, HttpOnly sessions, Handoff Queue, KB API, and SSE Chat."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

import jwt
import pymupdf
import pytest
from alembic import command
from alembic.config import Config
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from app.core import oauth as oauth_mod
from app.core.auth import JWTAuthConfig, JWTVerifier
from app.core.config import Settings, clear_settings_cache
from app.core.oauth import (
    OAuthFlowError,
    consume_oauth_state,
    create_google_authorization_url,
    provision_google_user_and_session,
    verify_google_id_token,
)
from app.database.session import get_session_factory, reset_engine
from app.main import create_app
from app.services import kb_service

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


def _make_pdf_bytes(text: str) -> bytes:
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), text)
    data = doc.tobytes()
    doc.close()
    return data


@pytest.fixture
def platform_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_path = tmp_path / "platform.db"
    db_url = f"sqlite:///{db_path}"
    private_pem, public_pem = _rsa_keypair()

    monkeypatch.setenv("DATABASE_URL", db_url)
    clear_settings_cache()
    reset_engine()

    cfg = Config(str(ALEMBIC_INI))
    cfg.set_main_option("script_location", str(ALEMBIC_DIR))
    cfg.set_main_option("sqlalchemy.url", db_url)
    command.upgrade(cfg, "head")

    settings = Settings(
        _env_file=None,
        database_url=db_url,
        google_oauth_client_id="google-client-test.apps.googleusercontent.com",
        google_oauth_client_secret="google-secret-never-leak",
        google_oauth_redirect_uri="http://127.0.0.1:8000/api/v1/auth/callback/google",
        oauth_frontend_redirect_url="http://localhost:5173/",
        oauth_admin_emails="boss@company.example",
        oauth_admin_default_workspace_id="team-ws",
        oauth_cookie_secure=False,
        kb_storage_dir=str(tmp_path / "kb"),
        rate_limit_enabled=False,
        auth_jwt_issuer="https://idp.test",
        auth_jwt_audience="maba-api",
        auth_jwt_algorithms="RS256",
        auth_jwt_public_key=public_pem,
    )
    app = create_app(settings=settings, dispose_engine_on_shutdown=True)
    app.state.token_verifier = JWTVerifier(JWTAuthConfig.from_settings(settings))

    def make_id_token(
        *,
        sub: str,
        email: str,
        nonce: str,
        email_verified: bool = True,
        name: str = "Test User",
        iss: str = "https://accounts.google.com",
    ) -> str:
        now = datetime.now(timezone.utc)
        return jwt.encode(
            {
                "sub": sub,
                "email": email,
                "email_verified": email_verified,
                "name": name,
                "nonce": nonce,
                "iss": iss,
                "aud": settings.google_oauth_client_id,
                "iat": int(now.timestamp()),
                "exp": int((now + timedelta(minutes=10)).timestamp()),
            },
            private_pem,
            algorithm="RS256",
        )

    yield app, settings, public_pem, make_id_token

    clear_settings_cache()
    reset_engine()


def test_oauth_providers_and_pkce_state_security(platform_env) -> None:
    app, settings, public_pem, make_id_token = platform_env
    with TestClient(app) as client:
        prov = client.get("/api/v1/auth/providers")
        assert prov.status_code == 200
        assert prov.json()["google"]["enabled"] is True
        assert "google-secret-never-leak" not in prov.text

    with get_session_factory()() as db:
        auth_url = create_google_authorization_url(db, settings)
        parsed = parse_qs(urlparse(auth_url).query)
        assert parsed["code_challenge_method"] == ["S256"]
        raw_state = parsed["state"][0]
        state_row = consume_oauth_state(db, raw_state=raw_state, provider="google")
        db.commit()

        # Single-use CSRF state cannot be replayed.
        with pytest.raises(OAuthFlowError):
            consume_oauth_state(db, raw_state=raw_state, provider="google")

        # Unverified email must fail closed.
        bad_tok = make_id_token(
            sub="g-1", email="unv@example.com", nonce=state_row.nonce, email_verified=False
        )
        with pytest.raises(OAuthFlowError, match="verified"):
            verify_google_id_token(
                bad_tok,
                expected_nonce=state_row.nonce,
                settings=settings,
                jwks_key_override=public_pem,
            )

        # Nonce mismatch must fail closed.
        good_tok = make_id_token(sub="g-1", email="u@example.com", nonce="other-nonce")
        with pytest.raises(OAuthFlowError, match="nonce"):
            verify_google_id_token(
                good_tok,
                expected_nonce=state_row.nonce,
                settings=settings,
                jwks_key_override=public_pem,
            )

        # Regular first-time user gets personal workspace (owner + sales_rep), NEVER admin.
        valid_tok = make_id_token(
            sub="g-user", email="member@example.com", nonce=state_row.nonce, name="Member"
        )
        claims = verify_google_id_token(
            valid_tok,
            expected_nonce=state_row.nonce,
            settings=settings,
            jwks_key_override=public_pem,
        )
        _, ws_id, raw_session = provision_google_user_and_session(db, claims, settings)
        assert ws_id.startswith("ws-")
        assert raw_session


def test_oauth_callback_cookie_session_admin_allowlist_and_logout(
    platform_env,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app, settings, public_pem, make_id_token = platform_env

    # Patch token exchange & JWKS key for deterministic offline OAuth callback test.
    captured_nonce: dict[str, str] = {}

    async def fake_exchange(*, code, code_verifier, settings, http_client=None):
        return {
            "id_token": make_id_token(
                sub="google-admin-1",
                email="boss@company.example",
                nonce=captured_nonce["nonce"],
                name="Team Admin",
            )
        }

    orig_verify = oauth_mod.verify_google_id_token
    monkeypatch.setattr("app.api.routes.auth.exchange_google_code", fake_exchange)
    monkeypatch.setattr(
        "app.api.routes.auth.verify_google_id_token",
        lambda tok, *, expected_nonce, settings: orig_verify(
            tok,
            expected_nonce=expected_nonce,
            settings=settings,
            jwks_key_override=public_pem,
        ),
    )

    with TestClient(app) as client:
        login_res = client.get("/api/v1/auth/login/google", follow_redirects=False)
        assert login_res.status_code == 302
        qs = parse_qs(urlparse(login_res.headers["location"]).query)
        captured_nonce["nonce"] = qs["nonce"][0]
        state = qs["state"][0]

        cb = client.get(
            f"/api/v1/auth/callback/google?code=mock-code&state={state}",
            follow_redirects=False,
        )
        assert cb.status_code == 302
        assert settings.oauth_session_cookie_name in cb.cookies
        assert "httponly" in cb.headers["set-cookie"].lower()

        me = client.get("/api/v1/auth/me")
        assert me.status_code == 200
        body = me.json()
        assert body["actor_id"] == "boss@company.example"
        assert body["workspace_id"] == "team-ws"
        assert "admin" in body["roles"]
        assert body["auth_source"] == "oauth_session"
        assert len(body["workspaces"]) == 2

        # Cannot switch to a workspace the user is not a member of.
        deny_sw = client.post("/api/v1/auth/switch-workspace", json={"workspace_id": "secret-other-ws"})
        assert deny_sw.status_code == 403

        # Switch to personal workspace works.
        personal_ws = next(w["id"] for w in body["workspaces"] if w["is_personal"])
        ok_sw = client.post("/api/v1/auth/switch-workspace", json={"workspace_id": personal_ws})
        assert ok_sw.status_code == 200
        assert ok_sw.json()["workspace_id"] == personal_ws

        # Logout revokes DB session immediately.
        assert client.post("/api/v1/auth/logout").status_code == 200
        assert client.get("/api/v1/auth/me").status_code == 401


def test_sse_stream_auto_handoff_queue_and_kb_upload_lifecycle(
    platform_env,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app, settings, _, _ = platform_env
    # Provision an admin OAuth session cookie directly via DB helper.
    with get_session_factory()() as db:
        _, _, admin_cookie = provision_google_user_and_session(
            db,
            {"sub": "adm", "email": "boss@company.example", "name": "Boss", "email_verified": True},
            settings,
        )
        _, _, user_cookie = provision_google_user_and_session(
            db,
            {"sub": "reg", "email": "regular@example.com", "name": "Reg", "email_verified": True},
            settings,
        )

    monkeypatch.setattr(
        "app.orchestrator.router.generate_response",
        lambda messages: SimpleNamespace(
            content=json.dumps(
                {
                    "selected_agent": "unknown",
                    "confidence": 0.4,
                    "handoff_required": True,
                    "reason": "Needs human specialist.",
                }
            )
        ),
    )

    indexed: list[str] = []
    deleted_ids: list[str] = []
    monkeypatch.setattr(
        kb_service,
        "upsert_document_chunks",
        lambda *, ids, documents, metadatas: (indexed.extend(ids) or len(documents)),
    )
    monkeypatch.setattr(
        kb_service,
        "delete_document_chunks",
        lambda *, doc_id: deleted_ids.append(doc_id),
    )
    # Also ensure route uses our monkeypatched function defaults:
    monkeypatch.setattr(
        "app.api.routes.kb.upload_and_index_pdf",
        lambda db, **kw: kb_service.upload_and_index_pdf(
            db,
            **kw,
            index_fn=lambda *, ids, documents, metadatas: (indexed.extend(ids) or len(documents)),
        ),
    )
    monkeypatch.setattr(
        "app.api.routes.kb.delete_knowledge_document",
        lambda db, **kw: kb_service.delete_knowledge_document(
            db,
            **kw,
            delete_chunks_fn=lambda *, doc_id: deleted_ids.append(doc_id),
        ),
    )

    with TestClient(app) as client:
        # 1. SSE chat stream emits status -> handoff -> done and creates HandoffTicket.
        client.cookies.set(settings.oauth_session_cookie_name, admin_cookie)
        stream_res = client.post(
            "/api/v1/chat/stream",
            json={"query": "I want to talk to a manager please."},
        )
        assert stream_res.status_code == 200
        assert "event: status" in stream_res.text
        assert "event: handoff" in stream_res.text
        assert "event: done" in stream_res.text

        q_res = client.get("/api/v1/handoffs")
        assert q_res.status_code == 200
        q_body = q_res.json()
        assert q_body["open_count"] == 1
        ticket_id = q_body["items"][0]["id"]

        resolved = client.patch(
            f"/api/v1/handoffs/{ticket_id}",
            json={"status": "resolved", "resolution_note": "Followed up with customer."},
        )
        assert resolved.status_code == 200
        assert resolved.json()["status"] == "resolved"

        # 2. Admin KB PDF upload -> index -> list -> delete; non-admin gets 403.
        pdf_bytes = _make_pdf_bytes("NovaTech Extended Warranty covers 3 years on Pro models.")
        upload = client.post(
            "/api/v1/admin/kb/documents",
            files={"file": ("warranty_addendum.pdf", pdf_bytes, "application/pdf")},
        )
        assert upload.status_code == 201
        doc_id = upload.json()["id"]
        assert len(indexed) >= 1

        # Reject non-PDF spoofed content.
        bad_pdf = client.post(
            "/api/v1/admin/kb/documents",
            files={"file": ("evil.pdf", b"not a pdf", "application/pdf")},
        )
        assert bad_pdf.status_code == 400

        # Protect bundled docs.
        assert client.delete("/api/v1/admin/kb/documents/bundled:Company_Profile").status_code == 400

        # Delete uploaded doc cleanly.
        assert client.delete(f"/api/v1/admin/kb/documents/{doc_id}").status_code == 200
        assert doc_id in deleted_ids

        # Non-admin (End User) denied on KB AND hand-off queue management.
        client.cookies.set(settings.oauth_session_cookie_name, user_cookie)
        assert client.get("/api/v1/admin/kb/documents").status_code == 403
        user_handoffs = client.get("/api/v1/handoffs")
        assert user_handoffs.status_code == 403


def test_email_password_register_login_logout_security(platform_env) -> None:
    app, settings, _, _ = platform_env
    from sqlalchemy import select
    from app.database.models import User

    with TestClient(app) as client:
        # Reject invalid email / short password.
        assert (
            client.post(
                "/api/v1/auth/register",
                json={"email": "not-an-email", "password": "Password123!", "display_name": "Bad"},
            ).status_code
            == 422
        )
        assert (
            client.post(
                "/api/v1/auth/register",
                json={"email": "short@example.com", "password": "123", "display_name": "Short"},
            ).status_code
            == 422
        )

        # Register normal user (even if email matches OAUTH_ADMIN_EMAILS, never auto-grants admin!).
        reg = client.post(
            "/api/v1/auth/register",
            json={
                "email": "boss@company.example",
                "password": "StrongPassword!23",
                "display_name": "Priya Shah",
            },
        )
        assert reg.status_code == 201
        assert settings.oauth_session_cookie_name in reg.cookies
        assert "httponly" in reg.headers["set-cookie"].lower()
        assert reg.json()["workspace_id"].startswith("ws-")

        me = client.get("/api/v1/auth/me")
        assert me.status_code == 200
        assert me.json()["actor_id"] == "boss@company.example"
        assert me.json()["display_name"] == "Priya Shah"
        assert "admin" not in me.json()["roles"]
        assert "owner" not in me.json()["roles"]
        assert "sales_rep" not in me.json()["roles"]
        assert "viewer" in me.json()["roles"]

        # Duplicate registration denied.
        dup = client.post(
            "/api/v1/auth/register",
            json={
                "email": "boss@company.example",
                "password": "OtherPassword!23",
                "display_name": "Dup",
            },
        )
        assert dup.status_code == 409

        # Logout revokes session.
        assert client.post("/api/v1/auth/logout").status_code == 200
        assert client.get("/api/v1/auth/me").status_code == 401

        # Wrong password and unknown user return identical generic 401.
        wrong_pw = client.post(
            "/api/v1/auth/login",
            json={"email": "boss@company.example", "password": "WrongPassword!"},
        )
        unknown_u = client.post(
            "/api/v1/auth/login",
            json={"email": "nobody@company.example", "password": "WrongPassword!"},
        )
        assert wrong_pw.status_code == 401
        assert unknown_u.status_code == 401
        assert wrong_pw.json()["detail"] == unknown_u.json()["detail"]

        # Correct password succeeds and restores workspace.
        ok = client.post(
            "/api/v1/auth/login",
            json={"email": "boss@company.example", "password": "StrongPassword!23"},
        )
        assert ok.status_code == 200
        assert client.get("/api/v1/auth/me").status_code == 200

    with get_session_factory()() as db:
        u = db.execute(select(User).where(User.email == "boss@company.example")).scalar_one()
        assert u.password_hash is not None
        assert u.password_hash.startswith("scrypt$")
        assert "StrongPassword!23" not in u.password_hash


@pytest.mark.anyio
async def test_end_user_callback_and_handoff_visible_to_admin_and_threads_persist(
    platform_env,
) -> None:
    app, settings, _, _ = platform_env
    from sqlalchemy import select
    from app.agents.sales_agent.auth import ActorContext
    from app.database.models import Lead
    from app.orchestrator.sales_lead_capture import capture_chat_lead_if_eligible
    from app.schemas.agent import AgentRequest, AgentResult

    with get_session_factory()() as db:
        _admin_user, admin_ws, admin_cookie = provision_google_user_and_session(
            db,
            {"sub": "g-admin-2", "email": "boss@company.example", "name": "Admin Boss"},
            settings,
        )
        assert admin_ws == "team-ws"

    with TestClient(app) as client:
        # 1. Normal end user registers (least-privilege viewer in personal workspace).
        reg = client.post(
            "/api/v1/auth/register",
            json={
                "email": "buyer@example.com",
                "password": "StrongPassword!23",
                "display_name": "Tushar Buyer",
            },
        )
        assert reg.status_code == 201
        buyer_ws = reg.json()["workspace_id"]
        assert buyer_ws != admin_ws

        # 2. Buyer clicks "Talk to human" -> ticket lands in Admin's inbox workspace.
        ho_res = client.post(
            "/api/v1/handoffs",
            json={
                "conversation_id": "conv-buyer-1",
                "query": "Please have a consultant call me.",
                "reason": "Customer requested a human agent from Chat.",
                "selected_agent": "unknown",
            },
        )
        assert ho_res.status_code == 201
        assert ho_res.json()["workspace_id"] == admin_ws
        # Viewer still cannot read Admin's hand-off queue or any leads in Admin's workspace.
        assert client.get("/api/v1/handoffs").status_code == 403
        buyer_leads_res = client.get("/api/v1/sales/leads")
        assert buyer_leads_res.status_code == 200
        assert buyer_leads_res.json()["items"] == []

        # 3. Buyer saves chat thread -> persists across logout & login.
        put_res = client.put(
            "/api/v1/chat/threads/conv-buyer-1",
            json={
                "title": "Need phone recommendation",
                "dataset_id": None,
                "last_agent": "sales",
                "is_greeting": False,
                "is_general_chat": False,
                "handoff_required": False,
                "updated_at_ms": 1735555555000,
                "entries": [
                    {
                        "id": "m1",
                        "role": "user",
                        "text": "I want a phone under 25k",
                        "timestamp": "2:00 PM",
                    }
                ],
            },
        )
        assert put_res.status_code == 200
        assert put_res.json()["id"] == "conv-buyer-1"

        assert client.post("/api/v1/auth/logout").status_code == 200
        assert client.get("/api/v1/chat/threads").status_code == 401

        relogin = client.post(
            "/api/v1/auth/login",
            json={"email": "buyer@example.com", "password": "StrongPassword!23"},
        )
        assert relogin.status_code == 200
        listed = client.get("/api/v1/chat/threads")
        assert listed.status_code == 200
        assert len(listed.json()["items"]) == 1
        assert listed.json()["items"][0]["title"] == "Need phone recommendation"

        # 4. End-user chat callback lead routes into Admin's workspace (team-ws).
        with get_session_factory()() as db:
            buyer_actor = ActorContext(
                actor_id="buyer@example.com",
                workspace_id=buyer_ws,
                roles=frozenset({"viewer"}),
                trusted=True,
                auth_source="oauth_session",
            )
            req = AgentRequest(
                query="My name is Tushar Buyer, email buyer@example.com, please call me about phones.",
                user_id="buyer@example.com",
                workspace_id=buyer_ws,
                conversation_id="conv-buyer-1",
                message_id="msg-1",
                metadata={"save_lead_on_contact": True},
            )
            base_res = AgentResult(
                selected_agent="sales",
                answer="Thanks!",
                confidence=0.9,
                handoff_required=False,
                metadata={
                    "sales": {
                        "extraction_status": "success",
                        "fields": {
                            "contact_name": "Tushar Buyer",
                            "contact_email": "buyer@example.com",
                            "interest": "phones",
                        },
                        "evidence": {
                            "contact_name": "My name is Tushar Buyer",
                            "contact_email": "email buyer@example.com",
                            "interest": "about phones",
                        },
                    }
                },
            )
            lead_info = await capture_chat_lead_if_eligible(
                req, base_res, actor=buyer_actor, db=db, settings=settings
            )
            db.commit()
            assert lead_info is not None and lead_info["saved"] is True
            lead_row = db.execute(
                select(Lead).where(Lead.id == lead_info["lead_id"])
            ).scalar_one()
            assert lead_row.workspace_id == admin_ws
            assert lead_row.scoring_breakdown["submitted_by_user_id"] == "buyer@example.com"
            assert lead_row.scoring_breakdown["source_workspace_id"] == buyer_ws

        # Buyer still cannot see their routed lead inside Admin's workspace.
        assert client.get("/api/v1/sales/leads").json()["items"] == []

        # 5. Admin logs in: sees buyer's handoff & callback lead, NOT buyer's private chats.
        client.cookies.clear()
        client.cookies.set(settings.oauth_session_cookie_name, admin_cookie)
        admin_handoffs = client.get("/api/v1/handoffs")
        assert admin_handoffs.status_code == 200
        assert any(item["user_id"] == "buyer@example.com" for item in admin_handoffs.json()["items"])

        admin_leads = client.get("/api/v1/sales/leads")
        assert admin_leads.status_code == 200
        assert any(item["contact_email"] == "buyer@example.com" for item in admin_leads.json()["items"])

        admin_threads = client.get("/api/v1/chat/threads")
        assert admin_threads.status_code == 200
        assert admin_threads.json()["items"] == []

        # Admin deleting buyer's thread ID cannot touch buyer's thread.
        assert client.delete("/api/v1/chat/threads/conv-buyer-1").status_code == 204
        client.cookies.clear()
        client.post(
            "/api/v1/auth/login",
            json={"email": "buyer@example.com", "password": "StrongPassword!23"},
        )
        assert len(client.get("/api/v1/chat/threads").json()["items"]) == 1
