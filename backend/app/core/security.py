"""Durable database-backed rate limiting and sanitized security audit logging."""

from __future__ import annotations

import logging
import math
import time
from datetime import datetime, timezone
from typing import Any, Protocol

from sqlalchemy import update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.agents.sales_agent.auth import ActorContext
from app.database.models import AuditLog, RateLimitBucket

logger = logging.getLogger(__name__)

_FORBIDDEN_AUDIT_KEY_FRAGMENTS = (
    "password",
    "secret",
    "token",
    "authorization",
    "api_key",
    "apikey",
    "body",
    "query",
    "email",
    "phone",
)


class RateLimitExceededError(RuntimeError):
    """Raised when a durable rate limit window is exhausted."""

    def __init__(self, *, retry_after_seconds: int, action: str) -> None:
        super().__init__(f"Rate limit exceeded for '{action}'.")
        self.retry_after_seconds = max(1, int(retry_after_seconds))
        self.action = action


class RateLimiter(Protocol):
    """Pluggable rate limiter interface (DB default; Redis adapter replaceable)."""

    def check_and_consume(
        self,
        session: Session,
        *,
        scope_key: str,
        action: str,
        limit: int,
        window_seconds: int,
    ) -> None:
        ...


class DatabaseRateLimiter:
    """Fixed-window durable counter persisted in ``rate_limit_buckets``.

    Shared across backend worker processes on PostgreSQL (and compatible with
    SQLite for local tests). Uses atomic SQL ``UPDATE request_count = request_count + 1``
    so concurrent requests inside the same window cannot drop increments.
    """

    def check_and_consume(
        self,
        session: Session,
        *,
        scope_key: str,
        action: str,
        limit: int,
        window_seconds: int,
    ) -> None:
        if limit < 1 or window_seconds < 1:
            raise ValueError("limit and window_seconds must be positive integers.")

        now_epoch = time.time()
        window_epoch = int(math.floor(now_epoch / window_seconds)) * window_seconds
        window_start = datetime.fromtimestamp(window_epoch, tz=timezone.utc)
        now_dt = datetime.fromtimestamp(now_epoch, tz=timezone.utc)
        retry_after = max(1, (window_epoch + window_seconds) - int(now_epoch))
        bucket_key = f"{action}:{scope_key}:{window_epoch}"[:255]

        # Attempt atomic increment if bucket already exists.
        try:
            inc_stmt = (
                update(RateLimitBucket)
                .where(
                    RateLimitBucket.bucket_key == bucket_key,
                    RateLimitBucket.request_count < limit,
                )
                .values(
                    request_count=RateLimitBucket.request_count + 1,
                    updated_at=now_dt,
                )
            )
            result = session.execute(inc_stmt)
            if result.rowcount and result.rowcount > 0:
                session.flush()
                return

            existing = session.get(RateLimitBucket, bucket_key)
            if existing is not None:
                raise RateLimitExceededError(
                    retry_after_seconds=retry_after,
                    action=action,
                )

            with session.begin_nested():
                session.add(
                    RateLimitBucket(
                        bucket_key=bucket_key,
                        window_seconds=window_seconds,
                        window_start=window_start,
                        request_count=1,
                        updated_at=now_dt,
                    )
                )
                session.flush()
            return
        except IntegrityError:
            # Concurrent worker created the bucket simultaneously; retry atomic increment.
            inc_retry = (
                update(RateLimitBucket)
                .where(
                    RateLimitBucket.bucket_key == bucket_key,
                    RateLimitBucket.request_count < limit,
                )
                .values(
                    request_count=RateLimitBucket.request_count + 1,
                    updated_at=now_dt,
                )
            )
            result = session.execute(inc_retry)
            if result.rowcount and result.rowcount > 0:
                session.flush()
                return
            raise RateLimitExceededError(
                retry_after_seconds=retry_after,
                action=action,
            )


DEFAULT_RATE_LIMITER = DatabaseRateLimiter()


def _sanitize_audit_details(details: dict[str, Any] | None) -> dict[str, Any] | None:
    if not details:
        return None
    sanitized: dict[str, Any] = {}
    for key, value in details.items():
        lowered = key.casefold()
        if any(fragment in lowered for fragment in _FORBIDDEN_AUDIT_KEY_FRAGMENTS):
            continue
        if isinstance(value, (str, int, float, bool)) or value is None:
            if isinstance(value, str) and len(value) > 256:
                sanitized[key] = value[:253] + "..."
            else:
                sanitized[key] = value
        elif isinstance(value, (list, tuple)):
            sanitized[key] = [
                str(item)[:64] for item in list(value)[:32]
            ]
    return sanitized or None


def record_audit_event(
    session: Session,
    *,
    actor: ActorContext,
    action: str,
    resource_type: str,
    outcome: str,
    resource_id: str | None = None,
    request_id: str | None = None,
    details: dict[str, Any] | None = None,
) -> AuditLog | None:
    """Append a sanitized audit record without breaking the caller on audit errors."""
    safe_details = _sanitize_audit_details(details)
    entry = AuditLog(
        workspace_id=actor.workspace_id,
        actor_id=actor.actor_id,
        actor_roles=sorted(actor.roles),
        action=action[:64],
        resource_type=resource_type[:64],
        resource_id=resource_id[:64] if resource_id else None,
        outcome=outcome[:32],
        request_id=request_id[:64] if request_id else None,
        details=safe_details,
    )
    try:
        with session.begin_nested():
            session.add(entry)
            session.flush()
    except SQLAlchemyError:
        logger.warning(
            "Failed to persist audit event action=%s outcome=%s resource_type=%s",
            action,
            outcome,
            resource_type,
        )
        return None
    logger.info(
        "audit action=%s outcome=%s workspace=%s resource_type=%s resource_id=%s request_id=%s",
        action,
        outcome,
        actor.workspace_id,
        resource_type,
        resource_id or "-",
        request_id or "-",
    )
    return entry
