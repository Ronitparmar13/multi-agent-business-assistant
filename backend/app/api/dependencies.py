"""FastAPI dependency providers for authentication, DB, SMTP, and rate limiting."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from pathlib import Path

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.agents.sales_agent.auth import ActorContext
from app.agents.sales_agent.email_drafts import DraftLLMFn
from app.agents.sales_agent.email_provider import (
    EmailProvider,
    build_email_provider_from_settings,
)
from app.agents.sales_agent.workflow import ExtractFn
from app.core.auth import (
    AuthenticationConfigurationError,
    AuthenticationError,
    TokenVerifier,
    VerifiedPrincipal,
    build_default_token_verifier,
)
from app.core.oauth import resolve_session_principal
from app.core.config import Settings, get_settings
from app.core.security import (
    DEFAULT_RATE_LIMITER,
    RateLimiter,
    RateLimitExceededError,
)
from app.database.session import get_db

_bearer_scheme = HTTPBearer(auto_error=False)


def get_runtime_settings(request: Request) -> Settings:
    settings = getattr(request.app.state, "settings", None)
    return get_settings() if settings is None else settings


def get_token_verifier(request: Request) -> TokenVerifier:
    verifier = getattr(request.app.state, "token_verifier", None)
    if verifier is None:
        return build_default_token_verifier(get_runtime_settings(request))
    return verifier


def get_email_provider(request: Request) -> EmailProvider:
    provider = getattr(request.app.state, "email_provider", None)
    if provider is None:
        return build_email_provider_from_settings(get_runtime_settings(request))
    return provider


def get_rate_limiter(request: Request) -> RateLimiter:
    limiter = getattr(request.app.state, "rate_limiter", None)
    return DEFAULT_RATE_LIMITER if limiter is None else limiter


def get_extract_fn(request: Request) -> ExtractFn | None:
    return getattr(request.app.state, "extract_fn", None)


def get_draft_llm_fn(request: Request) -> DraftLLMFn | None:
    return getattr(request.app.state, "draft_llm_fn", None)


def get_analytics_llm_fn(request: Request) -> Any:
    return getattr(request.app.state, "analytics_llm_fn", None)


def get_analytics_storage_dir(request: Request) -> Path | None:
    return getattr(request.app.state, "analytics_storage_dir", None)


def get_analytics_query_cache(request: Request) -> Any:
    return getattr(request.app.state, "analytics_query_cache", None)


def get_request_id(request: Request) -> str | None:
    return getattr(request.state, "request_id", None)


def get_current_principal(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
    verifier: TokenVerifier = Depends(get_token_verifier),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_runtime_settings),
) -> VerifiedPrincipal:
    """Verify either Bearer JWT or OAuth HttpOnly session cookie.

    Fails closed with HTTP 401 when neither credential is present/valid and
    HTTP 503 when JWT verification is requested while unconfigured.
    """
    if credentials is not None:
        if credentials.scheme.lower() != "bearer" or not credentials.credentials:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Authentication required.",
                headers={"WWW-Authenticate": "Bearer"},
            )
        try:
            return verifier.verify_bearer_token(credentials.credentials)
        except AuthenticationConfigurationError:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Authentication service is not configured.",
            ) from None
        except AuthenticationError:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid or expired authentication token.",
                headers={"WWW-Authenticate": "Bearer"},
            ) from None

    session_cookie = request.cookies.get(settings.oauth_session_cookie_name, "").strip()
    if session_cookie:
        try:
            principal = resolve_session_principal(db, session_cookie)
            db.commit()
            return principal
        except AuthenticationError:
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid or expired session.",
            ) from None
        except SQLAlchemyError:
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Authentication session storage is temporarily unavailable.",
            ) from None

    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Authentication required.",
        headers={"WWW-Authenticate": "Bearer"},
    )


def get_current_actor(
    principal: VerifiedPrincipal = Depends(get_current_principal),
) -> ActorContext:
    """Construct a trusted server-side ``ActorContext`` from a verified JWT."""
    return principal.to_actor_context()


def make_rate_limit_checker(
    *,
    action: str,
    limit_attr: str,
) -> Callable[..., None]:
    """Return a FastAPI dependency enforcing durable workspace/actor rate limits."""

    def _check(
        actor: ActorContext = Depends(get_current_actor),
        db: Session = Depends(get_db),
        settings: Settings = Depends(get_runtime_settings),
        limiter: RateLimiter = Depends(get_rate_limiter),
    ) -> None:
        if not settings.rate_limit_enabled:
            return
        limit = int(getattr(settings, limit_attr))
        scope_key = f"{actor.workspace_id}:{actor.actor_id}"
        try:
            limiter.check_and_consume(
                db,
                scope_key=scope_key,
                action=action,
                limit=limit,
                window_seconds=settings.rate_limit_window_seconds,
            )
            db.commit()
        except RateLimitExceededError as exc:
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Rate limit exceeded. Please retry later.",
                headers={"Retry-After": str(exc.retry_after_seconds)},
            ) from None
        except SQLAlchemyError:
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Rate limiting storage is temporarily unavailable.",
            ) from None

    return _check
