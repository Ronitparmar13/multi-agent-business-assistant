"""Trusted actor and authorization boundary for Sales Agent workflows.

Provider-independent FastAPI JWT verification is implemented in
``backend/app/core/auth.py`` (``JWTVerifier`` / ``TokenVerifier``). Verified
principals construct trusted actor contexts via
``VerifiedPrincipal.to_actor_context()``, and service functions validate every
operation through an injectable ``SalesAuthorizer``.

Security rules:
- ``ActorContext.trusted`` defaults to ``False`` and must be explicitly set
  only by a trusted server-side authentication boundary.
- A customer-supplied ``workspace_id`` is never trusted as authorization on its
  own; it must match ``actor.workspace_id``.
- Follow-up draft editing, approval, rejection, cancellation, and sending
  require ``sales_rep`` or ``admin`` role (never ``viewer`` or ``system``).
"""

from __future__ import annotations

from enum import Enum
from typing import Protocol

from pydantic import BaseModel, ConfigDict, Field


class SalesRole(str, Enum):
    SALES_REP = "sales_rep"
    ADMIN = "admin"
    SYSTEM = "system"
    VIEWER = "viewer"


READ_ALLOWED_ROLES = frozenset(
    {
        SalesRole.VIEWER.value,
        SalesRole.SALES_REP.value,
        SalesRole.ADMIN.value,
        SalesRole.SYSTEM.value,
    }
)
LEAD_WRITE_ALLOWED_ROLES = frozenset(
    {
        SalesRole.SALES_REP.value,
        SalesRole.ADMIN.value,
        SalesRole.SYSTEM.value,
    }
)
DRAFT_GENERATION_ALLOWED_ROLES = frozenset(
    {
        SalesRole.SALES_REP.value,
        SalesRole.ADMIN.value,
        SalesRole.SYSTEM.value,
    }
)
HUMAN_APPROVAL_ALLOWED_ROLES = frozenset(
    {
        SalesRole.SALES_REP.value,
        SalesRole.ADMIN.value,
    }
)


class SalesAuthorizationError(PermissionError):
    """Raised when an actor is untrusted, lacks role permission, or mismatches workspace."""


class ActorContext(BaseModel):
    """Server-side actor context passed across Sales workflow boundaries.

    Never construct ``ActorContext(..., trusted=True)`` directly from an
    unauthenticated HTTP request body.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    actor_id: str
    workspace_id: str
    roles: frozenset[str] = Field(default_factory=frozenset)
    trusted: bool = False
    auth_source: str = "unspecified"


class SalesAuthorizer(Protocol):
    """Injectable authorization boundary for Sales workflow operations."""

    def authorize_workspace_read(
        self,
        actor: ActorContext,
        workspace_id: str | None = None,
        *,
        action: str,
    ) -> str:
        ...

    def authorize_workspace_write(
        self,
        actor: ActorContext,
        workspace_id: str | None = None,
        *,
        action: str,
    ) -> str:
        ...

    def authorize_draft_generation(
        self,
        actor: ActorContext,
        workspace_id: str | None = None,
        *,
        action: str,
    ) -> str:
        ...

    def authorize_draft_approval(
        self,
        actor: ActorContext,
        workspace_id: str | None = None,
        *,
        action: str,
    ) -> str:
        ...


def _normalize_required_text(value: str, *, field_name: str) -> str:
    if not isinstance(value, str):
        raise SalesAuthorizationError(f"{field_name} must be a string.")
    cleaned = value.strip()
    if not cleaned:
        raise SalesAuthorizationError(f"{field_name} must not be blank.")
    return cleaned


def authorize_actor(
    actor: ActorContext,
    workspace_id: str | None,
    *,
    allowed_roles: frozenset[str],
    action: str,
) -> str:
    """Validate trust flag, actor identity, workspace match, and role membership."""
    if not isinstance(actor, ActorContext):
        raise SalesAuthorizationError(
            f"Action '{action}' requires a valid ActorContext."
        )
    if not actor.trusted:
        raise SalesAuthorizationError(
            f"Action '{action}' requires a trusted server-side actor context."
        )

    _normalize_required_text(actor.actor_id, field_name="actor_id")
    actor_workspace = _normalize_required_text(
        actor.workspace_id,
        field_name="actor.workspace_id",
    )

    if workspace_id is not None:
        target_workspace = _normalize_required_text(
            workspace_id,
            field_name="workspace_id",
        )
        if target_workspace != actor_workspace:
            raise SalesAuthorizationError(
                f"Action '{action}' denied: workspace mismatch."
            )

    actor_roles = {role.strip().lower() for role in actor.roles if isinstance(role, str)}
    if not (actor_roles & allowed_roles):
        raise SalesAuthorizationError(
            f"Action '{action}' denied: insufficient role permissions."
        )

    return actor_workspace


class DefaultTrustedAuthorizer:
    """Default fail-closed authorizer enforcing trusted actors and workspace match."""

    def authorize_workspace_read(
        self,
        actor: ActorContext,
        workspace_id: str | None = None,
        *,
        action: str,
    ) -> str:
        return authorize_actor(
            actor,
            workspace_id,
            allowed_roles=READ_ALLOWED_ROLES,
            action=action,
        )

    def authorize_workspace_write(
        self,
        actor: ActorContext,
        workspace_id: str | None = None,
        *,
        action: str,
    ) -> str:
        return authorize_actor(
            actor,
            workspace_id,
            allowed_roles=LEAD_WRITE_ALLOWED_ROLES,
            action=action,
        )

    def authorize_draft_generation(
        self,
        actor: ActorContext,
        workspace_id: str | None = None,
        *,
        action: str,
    ) -> str:
        return authorize_actor(
            actor,
            workspace_id,
            allowed_roles=DRAFT_GENERATION_ALLOWED_ROLES,
            action=action,
        )

    def authorize_draft_approval(
        self,
        actor: ActorContext,
        workspace_id: str | None = None,
        *,
        action: str,
    ) -> str:
        return authorize_actor(
            actor,
            workspace_id,
            allowed_roles=HUMAN_APPROVAL_ALLOWED_ROLES,
            action=action,
        )


DEFAULT_SALES_AUTHORIZER = DefaultTrustedAuthorizer()
