"""Authorization policy for Analytics Agent operations.

Reuses the canonical ``ActorContext`` and ``authorize_actor`` boundary from
``app.agents.sales_agent.auth`` so identity and trust semantics remain uniform
across the application. Only verified server-side principals construct
``ActorContext(..., trusted=True)``.
"""

from __future__ import annotations

from enum import Enum

from app.agents.sales_agent.auth import (
    ActorContext,
    SalesAuthorizationError,
    authorize_actor,
)


class AnalyticsRole(str, Enum):
    ADMIN = "admin"
    OWNER = "owner"
    BUSINESS_OWNER = "business_owner"
    ANALYST = "analyst"
    VIEWER = "viewer"
    SYSTEM = "system"


ANALYTICS_READ_ROLES = frozenset(
    {
        AnalyticsRole.ADMIN.value,
        AnalyticsRole.OWNER.value,
        AnalyticsRole.BUSINESS_OWNER.value,
        AnalyticsRole.ANALYST.value,
        AnalyticsRole.VIEWER.value,
        AnalyticsRole.SYSTEM.value,
    }
)
ANALYTICS_UPLOAD_ROLES = frozenset(
    {
        AnalyticsRole.ADMIN.value,
        AnalyticsRole.OWNER.value,
        AnalyticsRole.BUSINESS_OWNER.value,
        AnalyticsRole.ANALYST.value,
    }
)
ANALYTICS_QUERY_ROLES = frozenset(
    {
        AnalyticsRole.ADMIN.value,
        AnalyticsRole.OWNER.value,
        AnalyticsRole.BUSINESS_OWNER.value,
        AnalyticsRole.ANALYST.value,
        AnalyticsRole.SYSTEM.value,
    }
)
ANALYTICS_DELETE_ROLES = frozenset(
    {
        AnalyticsRole.ADMIN.value,
        AnalyticsRole.OWNER.value,
        AnalyticsRole.BUSINESS_OWNER.value,
    }
)


class AnalyticsAuthorizationError(PermissionError):
    """Raised when an actor is untrusted, lacks role permission, or mismatches workspace."""


def _authorize(
    actor: ActorContext,
    workspace_id: str | None,
    *,
    allowed_roles: frozenset[str],
    action: str,
) -> str:
    try:
        return authorize_actor(
            actor,
            workspace_id,
            allowed_roles=allowed_roles,
            action=action,
        )
    except SalesAuthorizationError as exc:
        raise AnalyticsAuthorizationError(str(exc)) from None


def authorize_analytics_read(
    actor: ActorContext,
    workspace_id: str | None = None,
    *,
    action: str = "analytics.read",
) -> str:
    return _authorize(actor, workspace_id, allowed_roles=ANALYTICS_READ_ROLES, action=action)


def authorize_analytics_upload(
    actor: ActorContext,
    workspace_id: str | None = None,
    *,
    action: str = "analytics.upload",
) -> str:
    return _authorize(actor, workspace_id, allowed_roles=ANALYTICS_UPLOAD_ROLES, action=action)


def authorize_analytics_query(
    actor: ActorContext,
    workspace_id: str | None = None,
    *,
    action: str = "analytics.query",
) -> str:
    return _authorize(actor, workspace_id, allowed_roles=ANALYTICS_QUERY_ROLES, action=action)


def authorize_analytics_delete(
    actor: ActorContext,
    workspace_id: str | None = None,
    *,
    action: str = "analytics.delete",
) -> str:
    return _authorize(actor, workspace_id, allowed_roles=ANALYTICS_DELETE_ROLES, action=action)
