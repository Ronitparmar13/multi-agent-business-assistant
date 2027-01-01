"""Google OAuth 2.0 / OIDC login, session cookie, workspace switching, and logout."""

from __future__ import annotations

import logging
import re
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agents.sales_agent.auth import (
    DRAFT_GENERATION_ALLOWED_ROLES,
    HUMAN_APPROVAL_ALLOWED_ROLES,
)
from app.api.dependencies import get_current_principal, get_runtime_settings
from app.core.auth import AuthenticationError, VerifiedPrincipal
from app.core.config import Settings
from app.core.oauth import (
    OAuthConfigurationError,
    OAuthFlowError,
    authenticate_email_user_and_session,
    consume_oauth_state,
    create_google_authorization_url,
    exchange_google_code,
    is_google_oauth_configured,
    list_user_workspaces,
    provision_google_user_and_session,
    register_email_user_and_session,
    revoke_session,
    switch_session_workspace,
    verify_google_id_token,
)
from app.database.models import User
from app.database.session import get_db

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class SwitchWorkspaceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    workspace_id: str = Field(..., min_length=1, max_length=64)


class EmailRegisterRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str = Field(..., min_length=3, max_length=320)
    password: str = Field(..., min_length=8, max_length=128)
    display_name: str = Field(..., min_length=1, max_length=255)

    @field_validator("email")
    @classmethod
    def valid_email(cls, value: str) -> str:
        cleaned = value.strip().lower()
        if not _EMAIL_RE.fullmatch(cleaned):
            raise ValueError("Please enter a valid email address.")
        return cleaned

    @field_validator("display_name")
    @classmethod
    def strip_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Display name is required.")
        return cleaned


class EmailLoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str = Field(..., min_length=3, max_length=320)
    password: str = Field(..., min_length=1, max_length=128)

    @field_validator("email")
    @classmethod
    def valid_email(cls, value: str) -> str:
        cleaned = value.strip().lower()
        if not _EMAIL_RE.fullmatch(cleaned):
            raise ValueError("Please enter a valid email address.")
        return cleaned


def _set_session_cookie(response: Response, settings: Settings, raw_token: str) -> None:
    response.set_cookie(
        key=settings.oauth_session_cookie_name,
        value=raw_token,
        max_age=settings.oauth_session_ttl_hours * 3600,
        httponly=True,
        samesite=settings.oauth_cookie_samesite,
        secure=settings.oauth_cookie_secure,
        path="/",
    )


def _frontend_error_redirect(settings: Settings, code: str) -> RedirectResponse:
    base = settings.oauth_frontend_redirect_url.rstrip("/")
    return RedirectResponse(
        url=f"{base}/?{urlencode({'auth_error': code})}",
        status_code=status.HTTP_302_FOUND,
    )


@router.get("/providers")
def get_auth_providers(
    settings: Settings = Depends(get_runtime_settings),
) -> dict:
    """Report available authentication methods without exposing any secrets."""
    google_ready = is_google_oauth_configured(settings)
    jwt_ready = bool(
        settings.auth_jwt_issuer.strip()
        and settings.auth_jwt_audience.strip()
        and (
            settings.auth_jwt_public_key.strip()
            or settings.auth_jwt_jwks_url.strip()
            or settings.auth_jwt_hs256_secret.strip()
        )
    )
    return {
        "email_password": {
            "enabled": True,
        },
        "google": {
            "enabled": google_ready,
            "login_url": "/api/v1/auth/login/google" if google_ready else None,
            "setup_hint": (
                None
                if google_ready
                else "Set GOOGLE_OAUTH_CLIENT_ID and GOOGLE_OAUTH_CLIENT_SECRET in .env to enable Google sign-in."
            ),
        },
        "bearer_jwt": {
            "enabled": jwt_ready,
        },
    }


@router.post("/register", status_code=status.HTTP_201_CREATED)
def register_with_email(
    payload: EmailRegisterRequest,
    response: Response,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_runtime_settings),
) -> dict:
    """Create a new email/password account with an isolated personal workspace."""
    try:
        user, workspace_id, raw_session_token = register_email_user_and_session(
            db,
            email=payload.email,
            password=payload.password,
            display_name=payload.display_name,
            settings=settings,
        )
    except OAuthFlowError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from None
    _set_session_cookie(response, settings, raw_session_token)
    return {
        "actor_id": user.email,
        "display_name": user.display_name,
        "workspace_id": workspace_id,
        "auth_source": "oauth_session",
    }


@router.post("/login")
def login_with_email(
    payload: EmailLoginRequest,
    response: Response,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_runtime_settings),
) -> dict:
    """Sign in with email and password, setting an HttpOnly server-side session cookie."""
    try:
        user, workspace_id, raw_session_token = authenticate_email_user_and_session(
            db,
            email=payload.email,
            password=payload.password,
            settings=settings,
        )
    except AuthenticationError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(exc),
        ) from None
    _set_session_cookie(response, settings, raw_session_token)
    return {
        "actor_id": user.email,
        "display_name": user.display_name,
        "workspace_id": workspace_id,
        "auth_source": "oauth_session",
    }


@router.get("/login/google")
def login_google(
    redirect_after: str = Query(default="/"),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_runtime_settings),
):
    try:
        auth_url = create_google_authorization_url(
            db, settings, redirect_after=redirect_after
        )
    except OAuthConfigurationError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Google OAuth is not configured on this server.",
        ) from None
    return RedirectResponse(url=auth_url, status_code=status.HTTP_302_FOUND)


@router.get("/callback/google")
async def callback_google(
    code: str | None = Query(default=None),
    state: str | None = Query(default=None),
    error: str | None = Query(default=None),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_runtime_settings),
):
    if error:
        logger.info("Google OAuth callback returned error=%s", error[:64])
        return _frontend_error_redirect(settings, "oauth_denied")
    if not code or not state:
        return _frontend_error_redirect(settings, "oauth_missing_params")

    try:
        state_row = consume_oauth_state(db, raw_state=state, provider="google")
        token_payload = await exchange_google_code(
            code=code,
            code_verifier=state_row.code_verifier,
            settings=settings,
        )
        claims = verify_google_id_token(
            token_payload["id_token"],
            expected_nonce=state_row.nonce,
            settings=settings,
        )
        _user, _ws_id, raw_session_token = provision_google_user_and_session(
            db, claims, settings
        )
    except OAuthConfigurationError:
        db.rollback()
        return _frontend_error_redirect(settings, "oauth_unconfigured")
    except OAuthFlowError as exc:
        db.rollback()
        logger.warning("Google OAuth callback failed reason=%s", str(exc)[:120])
        return _frontend_error_redirect(settings, "oauth_failed")

    redirect_target = settings.oauth_frontend_redirect_url.rstrip("/") + (
        state_row.redirect_after if state_row.redirect_after.startswith("/") else "/"
    )
    response = RedirectResponse(url=redirect_target, status_code=status.HTTP_302_FOUND)
    _set_session_cookie(response, settings, raw_session_token)
    return response


@router.get("/me")
def get_auth_me(
    principal: VerifiedPrincipal = Depends(get_current_principal),
    db: Session = Depends(get_db),
) -> dict:
    roles = sorted(principal.roles)
    role_set = set(roles)
    user_row = (
        db.execute(select(User).where(User.email == principal.user_id)).scalar_one_or_none()
        if principal.auth_source == "oauth_session"
        else None
    )
    workspaces = (
        list_user_workspaces(db, principal.user_id)
        if principal.auth_source == "oauth_session"
        else []
    )
    return {
        "actor_id": principal.user_id,
        "display_name": user_row.display_name if user_row else principal.user_id,
        "avatar_url": user_row.avatar_url if user_row else None,
        "workspace_id": principal.workspace_id,
        "roles": roles,
        "auth_source": principal.auth_source,
        "expires_at": principal.expires_at.isoformat(),
        "workspaces": workspaces,
        "can_edit_leads": bool(role_set & {"sales_rep", "admin"}),
        "can_generate_drafts": bool(role_set & DRAFT_GENERATION_ALLOWED_ROLES),
        "can_approve_and_send": bool(role_set & HUMAN_APPROVAL_ALLOWED_ROLES),
    }


@router.post("/switch-workspace")
def switch_workspace(
    payload: SwitchWorkspaceRequest,
    principal: VerifiedPrincipal = Depends(get_current_principal),
    db: Session = Depends(get_db),
) -> dict:
    if principal.auth_source != "oauth_session" or not principal.token_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Workspace switching is supported for OAuth sessions only.",
        )
    try:
        new_ws = switch_session_workspace(
            db,
            session_id=principal.token_id,
            target_workspace_id=payload.workspace_id.strip(),
        )
    except PermissionError:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You are not a member of the requested workspace.",
        ) from None
    return {"workspace_id": new_ws}


@router.post("/logout")
def logout(
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_runtime_settings),
) -> dict:
    raw_cookie = request.cookies.get(settings.oauth_session_cookie_name, "")
    if raw_cookie:
        revoke_session(db, raw_cookie)
    response.delete_cookie(
        key=settings.oauth_session_cookie_name,
        path="/",
        httponly=True,
        samesite=settings.oauth_cookie_samesite,
        secure=settings.oauth_cookie_secure,
    )
    return {"status": "signed_out"}
