"""Google OAuth 2.0 / OIDC (Authorization Code + PKCE) and DB session service.

Security invariants:
- Single-use CSRF ``state`` stored as SHA-256 hash in ``oauth_states``.
- PKCE S256 (``code_verifier`` / ``code_challenge``) and OIDC ``nonce`` verified.
- Google ID token signature verified against Google JWKS (RS256) with strict
  ``iss``, ``aud``, ``exp``, ``nonce``, and ``email_verified == True`` checks.
- Opaque session tokens are stored ONLY as SHA-256 hashes in ``user_sessions``.
- ``admin`` role is granted strictly via ``OAUTH_ADMIN_EMAILS`` allowlist.
- Never logs or returns client secrets, raw session tokens, or code verifiers.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlencode

import httpx
import jwt
from jwt import PyJWKClient
from jwt.exceptions import InvalidTokenError, PyJWKClientError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.auth import AuthenticationError, VerifiedPrincipal
from app.core.config import Settings
from app.database.models import (
    OAuthState,
    User,
    UserSession,
    Workspace,
    WorkspaceMembership,
)

GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_JWKS_URL = "https://www.googleapis.com/oauth2/v3/certs"
GOOGLE_ISSUERS = ("https://accounts.google.com", "accounts.google.com")

_google_jwks_client: PyJWKClient | None = None


class OAuthConfigurationError(RuntimeError):
    """Raised when Google OAuth environment credentials are not configured."""


class OAuthFlowError(PermissionError):
    """Raised when OAuth state, PKCE, token exchange, or ID token checks fail."""


def sha256_hex(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def is_google_oauth_configured(settings: Settings) -> bool:
    return bool(
        settings.google_oauth_client_id.strip()
        and settings.google_oauth_client_secret.strip()
        and settings.google_oauth_redirect_uri.strip()
    )


def _parse_admin_emails(raw: str) -> frozenset[str]:
    return frozenset(
        item.strip().lower() for item in raw.split(",") if item.strip()
    )


def _pkce_challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def _safe_relative_redirect(raw: str | None) -> str:
    if not raw:
        return "/"
    cleaned = raw.strip()
    if cleaned.startswith("/") and not cleaned.startswith("//"):
        return cleaned[:512]
    return "/"


def _get_google_jwks_client() -> PyJWKClient:
    global _google_jwks_client
    if _google_jwks_client is None:
        _google_jwks_client = PyJWKClient(
            GOOGLE_JWKS_URL,
            cache_jwk_set=True,
            lifespan=3600,
        )
    return _google_jwks_client


def create_google_authorization_url(
    db: Session,
    settings: Settings,
    *,
    redirect_after: str = "/",
) -> str:
    """Create a single-use PKCE/CSRF state row and return Google's consent URL."""
    if not is_google_oauth_configured(settings):
        raise OAuthConfigurationError(
            "Google OAuth credentials are not configured on this server."
        )

    raw_state = secrets.token_urlsafe(32)
    code_verifier = secrets.token_urlsafe(48)
    nonce = secrets.token_urlsafe(32)
    expires_at = _utcnow() + timedelta(seconds=settings.oauth_state_ttl_seconds)

    db.add(
        OAuthState(
            state_hash=sha256_hex(raw_state),
            provider="google",
            code_verifier=code_verifier,
            nonce=nonce,
            redirect_after=_safe_relative_redirect(redirect_after),
            expires_at=expires_at,
        )
    )
    db.commit()

    params = {
        "client_id": settings.google_oauth_client_id.strip(),
        "redirect_uri": settings.google_oauth_redirect_uri.strip(),
        "response_type": "code",
        "scope": "openid email profile",
        "state": raw_state,
        "nonce": nonce,
        "code_challenge": _pkce_challenge(code_verifier),
        "code_challenge_method": "S256",
        "prompt": "select_account",
        "access_type": "online",
    }
    return f"{GOOGLE_AUTH_URL}?{urlencode(params)}"


def consume_oauth_state(db: Session, *, raw_state: str, provider: str) -> OAuthState:
    """Atomically fetch and consume a single-use OAuth state record."""
    if not raw_state or len(raw_state) > 256:
        raise OAuthFlowError("Invalid OAuth state parameter.")

    record = db.get(OAuthState, sha256_hex(raw_state))
    now = _utcnow()
    if record is None or record.provider != provider:
        raise OAuthFlowError("Unknown or invalid OAuth state.")
    if record.consumed_at is not None:
        raise OAuthFlowError("OAuth state has already been used.")
    if _as_utc(record.expires_at) <= now:
        raise OAuthFlowError("OAuth login session has expired. Please try again.")

    record.consumed_at = now
    db.flush()
    return record


async def exchange_google_code(
    *,
    code: str,
    code_verifier: str,
    settings: Settings,
    http_client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """Exchange authorization code + PKCE verifier for Google tokens."""
    if not is_google_oauth_configured(settings):
        raise OAuthConfigurationError("Google OAuth credentials are not configured.")

    data = {
        "code": code,
        "client_id": settings.google_oauth_client_id.strip(),
        "client_secret": settings.google_oauth_client_secret.strip(),
        "redirect_uri": settings.google_oauth_redirect_uri.strip(),
        "grant_type": "authorization_code",
        "code_verifier": code_verifier,
    }
    close_client = http_client is None
    client = http_client or httpx.AsyncClient(timeout=15.0)
    try:
        resp = await client.post(GOOGLE_TOKEN_URL, data=data)
    except httpx.HTTPError as exc:
        raise OAuthFlowError(f"Google token exchange failed ({type(exc).__name__}).") from None
    finally:
        if close_client:
            await client.aclose()

    if resp.status_code != 200:
        raise OAuthFlowError("Google rejected the authorization code.")
    payload = resp.json()
    if not isinstance(payload, dict) or not isinstance(payload.get("id_token"), str):
        raise OAuthFlowError("Google token response did not include an ID token.")
    return payload


def verify_google_id_token(
    id_token: str,
    *,
    expected_nonce: str,
    settings: Settings,
    jwks_key_override: Any = None,
) -> dict[str, Any]:
    """Verify Google RS256 ID token signature, audience, issuer, nonce, and email_verified."""
    try:
        if jwks_key_override is not None:
            key = jwks_key_override
        else:
            key = _get_google_jwks_client().get_signing_key_from_jwt(id_token).key

        claims = jwt.decode(
            id_token,
            key=key,
            algorithms=["RS256"],
            audience=settings.google_oauth_client_id.strip(),
            options={
                "verify_signature": True,
                "verify_exp": True,
                "verify_aud": True,
                "verify_iss": False,
                "require": ["sub", "email", "exp", "aud", "iss"],
            },
        )
    except (InvalidTokenError, PyJWKClientError):
        raise OAuthFlowError("Google ID token verification failed.") from None

    if str(claims.get("iss", "")) not in GOOGLE_ISSUERS:
        raise OAuthFlowError("Invalid Google ID token issuer.")
    if not secrets.compare_digest(str(claims.get("nonce", "")), expected_nonce):
        raise OAuthFlowError("Google ID token nonce mismatch.")
    if claims.get("email_verified") is not True:
        raise OAuthFlowError("Google account email must be verified to sign in.")
    email = str(claims.get("email", "")).strip().lower()
    sub = str(claims.get("sub", "")).strip()
    if not email or not sub:
        raise OAuthFlowError("Google ID token missing required identity claims.")
    return claims


def _ensure_membership(
    db: Session,
    *,
    user_id: str,
    workspace_id: str,
    role: str,
) -> None:
    existing = db.execute(
        select(WorkspaceMembership).where(
            WorkspaceMembership.user_id == user_id,
            WorkspaceMembership.workspace_id == workspace_id,
            WorkspaceMembership.role == role,
        )
    ).scalar_one_or_none()
    if existing is None:
        db.add(
            WorkspaceMembership(
                user_id=user_id,
                workspace_id=workspace_id,
                role=role,
            )
        )
        db.flush()


def provision_google_user_and_session(
    db: Session,
    claims: dict[str, Any],
    settings: Settings,
) -> tuple[User, str, str]:
    """Upsert Google user, ensure personal workspace/memberships, and create DB session.

    Returns ``(user, active_workspace_id, raw_session_token)``.
    """
    sub = str(claims["sub"]).strip()
    email = str(claims["email"]).strip().lower()
    display_name = str(claims.get("name") or email.split("@")[0]).strip()[:255]
    avatar_raw = claims.get("picture")
    avatar_url = (
        avatar_raw.strip()[:1024]
        if isinstance(avatar_raw, str) and avatar_raw.strip().startswith("https://")
        else None
    )

    user = db.execute(
        select(User).where(
            User.oauth_provider == "google",
            User.oauth_subject == sub,
        )
    ).scalar_one_or_none()

    if user is None:
        # Link by verified email if an account already exists with verified email.
        by_email = db.execute(select(User).where(User.email == email)).scalar_one_or_none()
        if by_email is not None:
            raise OAuthFlowError(
                "An account with this email is already registered under a different sign-in."
            )
        user = User(
            id=str(uuid.uuid4()),
            email=email,
            email_verified=True,
            display_name=display_name,
            avatar_url=avatar_url,
            oauth_provider="google",
            oauth_subject=sub,
            is_active=True,
        )
        db.add(user)
        db.flush()
    else:
        if not user.is_active:
            raise OAuthFlowError("This account has been disabled.")
        user.display_name = display_name
        user.avatar_url = avatar_url
        user.email_verified = True
        db.flush()

    # Personal isolated workspace for every first-time user.
    personal_ws_id = f"ws-{user.id[:12]}"
    personal_ws = db.get(Workspace, personal_ws_id)
    if personal_ws is None:
        personal_ws = Workspace(
            id=personal_ws_id,
            name=f"{display_name}'s Workspace",
            slug=personal_ws_id,
            is_personal=True,
            created_by_user_id=user.id,
        )
        db.add(personal_ws)
        db.flush()

    # Owner of their own personal workspace + sales_rep so they can exercise core tools.
    # End-user signup receives least-privilege viewer role only (never owner/sales_rep/admin).
    _ensure_membership(db, user_id=user.id, workspace_id=personal_ws.id, role="viewer")

    is_admin = email in _parse_admin_emails(settings.oauth_admin_emails)
    active_workspace_id = personal_ws.id
    if is_admin:
        _ensure_membership(db, user_id=user.id, workspace_id=personal_ws.id, role="admin")
        default_admin_ws = settings.oauth_admin_default_workspace_id.strip()
        if default_admin_ws:
            admin_ws = db.get(Workspace, default_admin_ws)
            if admin_ws is None:
                admin_ws = Workspace(
                    id=default_admin_ws,
                    name="Team Workspace",
                    slug=default_admin_ws.lower()[:128],
                    is_personal=False,
                    created_by_user_id=user.id,
                )
                db.add(admin_ws)
                db.flush()
            for role in ("admin", "owner", "sales_rep", "analyst"):
                _ensure_membership(
                    db, user_id=user.id, workspace_id=admin_ws.id, role=role
                )
            active_workspace_id = admin_ws.id

    raw_session_token = secrets.token_urlsafe(32)
    now = _utcnow()
    expires_at = now + timedelta(hours=settings.oauth_session_ttl_hours)
    db.add(
        UserSession(
            token_hash=sha256_hex(raw_session_token),
            user_id=user.id,
            workspace_id=active_workspace_id,
            expires_at=expires_at,
            last_seen_at=now,
        )
    )
    db.commit()
    return user, active_workspace_id, raw_session_token


def resolve_session_principal(
    db: Session,
    raw_session_token: str,
) -> VerifiedPrincipal:
    """Resolve an opaque session cookie to a ``VerifiedPrincipal``."""
    cleaned = (raw_session_token or "").strip()
    if not cleaned or len(cleaned) > 256:
        raise AuthenticationError("Invalid session token.")

    session_row = db.execute(
        select(UserSession).where(UserSession.token_hash == sha256_hex(cleaned))
    ).scalar_one_or_none()
    now = _utcnow()
    if session_row is None or session_row.revoked_at is not None:
        raise AuthenticationError("Session is invalid or revoked.")
    if _as_utc(session_row.expires_at) <= now:
        raise AuthenticationError("Session has expired.")

    user = db.get(User, session_row.user_id)
    if user is None or not user.is_active:
        raise AuthenticationError("Account is inactive or unavailable.")

    memberships = db.execute(
        select(WorkspaceMembership.role).where(
            WorkspaceMembership.user_id == user.id,
            WorkspaceMembership.workspace_id == session_row.workspace_id,
        )
    ).scalars().all()
    roles = frozenset(r.strip().lower() for r in memberships if r and r.strip())

    session_row.last_seen_at = now
    db.flush()

    return VerifiedPrincipal(
        user_id=user.email,
        workspace_id=session_row.workspace_id,
        roles=roles,
        issuer="oauth:google",
        audience=("maba-web",),
        token_id=session_row.id,
        expires_at=_as_utc(session_row.expires_at),
        auth_source="oauth_session",
    )


def list_user_workspaces(db: Session, user_email: str) -> list[dict[str, Any]]:
    user = db.execute(select(User).where(User.email == user_email)).scalar_one_or_none()
    if user is None:
        return []
    memberships = db.execute(
        select(Workspace, WorkspaceMembership.role)
        .join(WorkspaceMembership, WorkspaceMembership.workspace_id == Workspace.id)
        .where(WorkspaceMembership.user_id == user.id)
    ).all()
    grouped: dict[str, dict[str, Any]] = {}
    for ws, role in memberships:
        entry = grouped.setdefault(
            ws.id,
            {
                "id": ws.id,
                "name": ws.name,
                "is_personal": ws.is_personal,
                "roles": [],
            },
        )
        entry["roles"].append(role)
    for entry in grouped.values():
        entry["roles"] = sorted(set(entry["roles"]))
    return sorted(grouped.values(), key=lambda x: (not x["is_personal"], x["id"]))


def switch_session_workspace(
    db: Session,
    *,
    session_id: str,
    target_workspace_id: str,
) -> str:
    session_row = db.get(UserSession, session_id)
    if session_row is None or session_row.revoked_at is not None:
        raise AuthenticationError("Session is invalid or revoked.")
    allowed = db.execute(
        select(WorkspaceMembership.id).where(
            WorkspaceMembership.user_id == session_row.user_id,
            WorkspaceMembership.workspace_id == target_workspace_id,
        )
    ).first()
    if allowed is None:
        raise PermissionError("You are not a member of the requested workspace.")
    session_row.workspace_id = target_workspace_id
    db.commit()
    return target_workspace_id


def revoke_session(db: Session, raw_session_token: str) -> None:
    if not raw_session_token:
        return
    session_row = db.execute(
        select(UserSession).where(UserSession.token_hash == sha256_hex(raw_session_token))
    ).scalar_one_or_none()
    if session_row is not None and session_row.revoked_at is None:
        session_row.revoked_at = _utcnow()
        db.commit()


# ---------------- Email + Password Authentication (scrypt) ----------------

_SCRYPT_N = 16384
_SCRYPT_R = 8
_SCRYPT_P = 1
_SCRYPT_DKLEN = 64


def hash_password(password: str) -> str:
    """Hash a plaintext password using stdlib scrypt with random 16-byte salt."""
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=_SCRYPT_N,
        r=_SCRYPT_R,
        p=_SCRYPT_P,
        dklen=_SCRYPT_DKLEN,
    )
    return (
        f"scrypt${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}$"
        f"{base64.urlsafe_b64encode(salt).decode('ascii')}$"
        f"{base64.urlsafe_b64encode(digest).decode('ascii')}"
    )


def verify_password(password: str, stored_hash: str | None) -> bool:
    """Constant-time verification against a stored scrypt hash."""
    if not stored_hash or not password:
        return False
    parts = stored_hash.split("$")
    if len(parts) != 6 or parts[0] != "scrypt":
        return False
    try:
        n_val, r_val, p_val = int(parts[1]), int(parts[2]), int(parts[3])
        salt = base64.urlsafe_b64decode(parts[4].encode("ascii"))
        expected = base64.urlsafe_b64decode(parts[5].encode("ascii"))
        actual = hashlib.scrypt(
            password.encode("utf-8"),
            salt=salt,
            n=n_val,
            r=r_val,
            p=p_val,
            dklen=len(expected),
        )
        return hmac.compare_digest(actual, expected)
    except (ValueError, TypeError):
        return False


def _issue_session_for_user(
    db: Session,
    *,
    user: User,
    workspace_id: str,
    settings: Settings,
) -> str:
    raw_session_token = secrets.token_urlsafe(32)
    now = _utcnow()
    expires_at = now + timedelta(hours=settings.oauth_session_ttl_hours)
    db.add(
        UserSession(
            token_hash=sha256_hex(raw_session_token),
            user_id=user.id,
            workspace_id=workspace_id,
            expires_at=expires_at,
            last_seen_at=now,
        )
    )
    db.commit()
    return raw_session_token


def register_email_user_and_session(
    db: Session,
    *,
    email: str,
    password: str,
    display_name: str,
    settings: Settings,
) -> tuple[User, str, str]:
    """Create a new email/password account with its own isolated personal workspace.

    Security invariant: self-registered email accounts NEVER automatically receive
    the ``admin`` role because email ownership has not yet been verified by an IdP.
    """
    normalized_email = email.strip().lower()
    existing = db.execute(
        select(User).where(User.email == normalized_email)
    ).scalar_one_or_none()
    if existing is not None:
        raise OAuthFlowError("An account with this email already exists. Please sign in.")

    clean_name = (display_name or normalized_email.split("@")[0]).strip()[:255]
    user = User(
        id=str(uuid.uuid4()),
        email=normalized_email,
        email_verified=False,
        display_name=clean_name,
        avatar_url=None,
        oauth_provider="email",
        oauth_subject=normalized_email,
        password_hash=hash_password(password),
        is_active=True,
    )
    db.add(user)
    db.flush()

    personal_ws_id = f"ws-{user.id[:12]}"
    personal_ws = Workspace(
        id=personal_ws_id,
        name=f"{clean_name}'s Workspace",
        slug=personal_ws_id,
        is_personal=True,
        created_by_user_id=user.id,
    )
    db.add(personal_ws)
    db.flush()

    # End-user signup receives least-privilege viewer role only (never owner/sales_rep/admin).
    _ensure_membership(db, user_id=user.id, workspace_id=personal_ws.id, role="viewer")

    raw_session_token = _issue_session_for_user(
        db, user=user, workspace_id=personal_ws.id, settings=settings
    )
    return user, personal_ws.id, raw_session_token


def authenticate_email_user_and_session(
    db: Session,
    *,
    email: str,
    password: str,
    settings: Settings,
) -> tuple[User, str, str]:
    """Verify email/password credentials and create an HttpOnly DB session."""
    normalized_email = email.strip().lower()
    user = db.execute(
        select(User).where(User.email == normalized_email)
    ).scalar_one_or_none()
    if user is None or not user.password_hash:
        raise AuthenticationError("Invalid email or password.")
    if not user.is_active:
        raise AuthenticationError("This account has been disabled.")
    if not verify_password(password, user.password_hash):
        raise AuthenticationError("Invalid email or password.")

    memberships = db.execute(
        select(WorkspaceMembership.workspace_id, WorkspaceMembership.role)
        .where(WorkspaceMembership.user_id == user.id)
        .order_by(WorkspaceMembership.created_at.asc(), WorkspaceMembership.workspace_id.asc())
    ).all()
    if not memberships:
        personal_ws_id = f"ws-{user.id[:12]}"
        if db.get(Workspace, personal_ws_id) is None:
            db.add(
                Workspace(
                    id=personal_ws_id,
                    name=f"{user.display_name}'s Workspace",
                    slug=personal_ws_id,
                    is_personal=True,
                    created_by_user_id=user.id,
                )
            )
            db.flush()
        _ensure_membership(db, user_id=user.id, workspace_id=personal_ws_id, role="viewer")
        active_ws = personal_ws_id
    else:
        default_admin_ws = settings.oauth_admin_default_workspace_id.strip()
        ws_ids = [ws_id for ws_id, _role in memberships]
        roles = {role.lower() for _ws_id, role in memberships}
        if "admin" in roles and default_admin_ws and default_admin_ws in ws_ids:
            active_ws = default_admin_ws
        else:
            admin_ws_id = next(
                (ws_id for ws_id, role in memberships if role.lower() == "admin"),
                None,
            )
            active_ws = admin_ws_id or ws_ids[0]

    raw_session_token = _issue_session_for_user(
        db, user=user, workspace_id=active_ws, settings=settings
    )
    return user, active_ws, raw_session_token


def resolve_inbox_workspace_id(
    db: Session | None,
    *,
    actor_workspace_id: str,
    actor_roles: frozenset[str],
    settings: Settings | None = None,
) -> str:
    """Resolve the shared business inbox workspace for end-user inquiries & hand-offs.

    Security invariants:
    - Staff actors (``admin``, ``owner``, ``sales_rep``) always keep their active workspace.
    - Least-privilege end users (``viewer``) cannot read or enumerate the resolved workspace;
      this helper is strictly write-only server routing for callbacks, orders, and escalations.
    - Never accepts a client-supplied target workspace ID.
    - Safely falls back to ``actor_workspace_id`` if no admin workspace exists (e.g. isolated tests).
    """
    normalized_roles = {r.strip().lower() for r in actor_roles if r and r.strip()}
    if normalized_roles & {"admin", "owner", "sales_rep"}:
        return actor_workspace_id
    if db is None:
        return actor_workspace_id

    try:
        if settings is not None:
            preferred = settings.oauth_admin_default_workspace_id.strip()
            if preferred:
                has_staff = db.execute(
                    select(WorkspaceMembership.workspace_id)
                    .where(
                        WorkspaceMembership.workspace_id == preferred,
                        WorkspaceMembership.role.in_(("admin", "owner")),
                    )
                    .limit(1)
                ).scalar_one_or_none()
                if has_staff:
                    return has_staff

        admin_ws = db.execute(
            select(WorkspaceMembership.workspace_id)
            .where(WorkspaceMembership.role == "admin")
            .order_by(
                WorkspaceMembership.created_at.asc(),
                WorkspaceMembership.workspace_id.asc(),
            )
            .limit(1)
        ).scalar_one_or_none()
        return admin_ws or actor_workspace_id
    except Exception:
        return actor_workspace_id
