"""Provider-independent JWT authentication and principal resolution.

Security invariants:
- Fail closed on missing auth configuration, missing/malformed headers,
  invalid signatures, wrong issuer/audience, disallowed algorithms, or
  expired/missing required claims.
- Only ``VerifiedPrincipal.to_actor_context()`` constructs
  ``ActorContext(..., trusted=True)`` in the HTTP layer.
- Never trust ``trusted``, roles, user identity, or ``workspace_id`` supplied
  in an HTTP request body.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Protocol

import jwt
from jwt import PyJWKClient
from jwt.exceptions import InvalidTokenError, PyJWKClientError
from pydantic import BaseModel, ConfigDict, Field

from app.agents.sales_agent.auth import ActorContext
from app.core.config import Settings, get_settings

MAX_JWT_TOKEN_LENGTH = 8_192
MAX_WORKSPACE_ID_LENGTH = 64
MIN_HMAC_SECRET_LENGTH = 32

_SUPPORTED_ALGORITHMS = frozenset(
    {"RS256", "RS384", "RS512", "ES256", "ES384", "ES512", "HS256", "HS384", "HS512"}
)
_HMAC_ALGORITHMS = frozenset({"HS256", "HS384", "HS512"})
_ASYMMETRIC_ALGORITHMS = _SUPPORTED_ALGORITHMS - _HMAC_ALGORITHMS


class AuthenticationError(PermissionError):
    """Raised when a bearer token is missing, malformed, expired, or invalid."""


class AuthenticationConfigurationError(RuntimeError):
    """Raised when server-side JWT verification is not safely configured."""


class VerifiedPrincipal(BaseModel):
    """Verified identity derived solely from a cryptographically verified JWT."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    user_id: str
    workspace_id: str
    roles: frozenset[str] = Field(default_factory=frozenset)
    issuer: str
    audience: tuple[str, ...]
    token_id: str | None = None
    expires_at: datetime
    auth_source: str = "jwt"

    def to_actor_context(self) -> ActorContext:
        """Construct a trusted server-side ``ActorContext`` for service calls."""
        return ActorContext(
            actor_id=self.user_id,
            workspace_id=self.workspace_id,
            roles=self.roles,
            trusted=True,
            auth_source=self.auth_source,
        )


class RoleResolver(Protocol):
    """Abstraction allowing future server-side membership/DB role resolution."""

    def resolve_roles(
        self,
        *,
        claims: dict[str, Any],
        user_id: str,
        workspace_id: str,
    ) -> frozenset[str]:
        ...


class ClaimRoleResolver:
    """Resolve roles from a verified JWT claim path (supports dotted nesting)."""

    def __init__(self, claim_path: str = "roles") -> None:
        self._claim_path = claim_path.strip() or "roles"

    def resolve_roles(
        self,
        *,
        claims: dict[str, Any],
        user_id: str,
        workspace_id: str,
    ) -> frozenset[str]:
        raw = _extract_claim(claims, self._claim_path)
        if raw is None:
            return frozenset()
        if isinstance(raw, str):
            parts = raw.replace(",", " ").split()
            return frozenset(part.strip().lower() for part in parts if part.strip())
        if isinstance(raw, Iterable) and not isinstance(raw, (bytes, dict)):
            roles: set[str] = set()
            for item in raw:
                if isinstance(item, str) and item.strip():
                    roles.add(item.strip().lower())
            return frozenset(roles)
        return frozenset()


class TokenVerifier(Protocol):
    """Provider-independent bearer token verification interface."""

    def verify_bearer_token(self, token: str) -> VerifiedPrincipal:
        ...


def _extract_claim(claims: dict[str, Any], dotted_path: str) -> Any:
    current: Any = claims
    for segment in dotted_path.split("."):
        if not isinstance(current, dict) or segment not in current:
            return None
        current = current[segment]
    return current


def _parse_algorithms(raw_algorithms: str) -> tuple[str, ...]:
    items = [item.strip().upper() for item in raw_algorithms.split(",") if item.strip()]
    if not items:
        raise AuthenticationConfigurationError(
            "AUTH_JWT_ALGORITHMS must list at least one allowed signing algorithm."
        )
    disallowed = [alg for alg in items if alg not in _SUPPORTED_ALGORITHMS]
    if disallowed:
        raise AuthenticationConfigurationError(
            f"Unsupported or disallowed JWT algorithm(s): {', '.join(disallowed)}."
        )
    return tuple(dict.fromkeys(items))


def _normalize_pem(raw_pem: str) -> str:
    return raw_pem.replace("\\n", "\n").strip()


@dataclass(frozen=True)
class JWTAuthConfig:
    """Validated JWT verification settings independent of any single IdP."""

    issuer: str
    audience: str
    algorithms: tuple[str, ...]
    public_key: str = ""
    jwks_url: str = ""
    hs256_secret: str = ""
    leeway_seconds: int = 30
    jwks_cache_ttl_seconds: int = 300
    claim_sub: str = "sub"
    claim_workspace_id: str = "workspace_id"
    claim_roles: str = "roles"

    @classmethod
    def from_settings(cls, settings: Settings | None = None) -> JWTAuthConfig:
        cfg = get_settings() if settings is None else settings
        return cls(
            issuer=cfg.auth_jwt_issuer.strip(),
            audience=cfg.auth_jwt_audience.strip(),
            algorithms=_parse_algorithms(cfg.auth_jwt_algorithms),
            public_key=_normalize_pem(cfg.auth_jwt_public_key),
            jwks_url=cfg.auth_jwt_jwks_url.strip(),
            hs256_secret=cfg.auth_jwt_hs256_secret,
            leeway_seconds=cfg.auth_jwt_leeway_seconds,
            jwks_cache_ttl_seconds=cfg.auth_jwks_cache_ttl_seconds,
            claim_sub=cfg.auth_claim_sub.strip() or "sub",
            claim_workspace_id=cfg.auth_claim_workspace_id.strip() or "workspace_id",
            claim_roles=cfg.auth_claim_roles.strip() or "roles",
        )

    def validate(self) -> None:
        missing: list[str] = []
        if not self.issuer:
            missing.append("AUTH_JWT_ISSUER")
        if not self.audience:
            missing.append("AUTH_JWT_AUDIENCE")
        if missing:
            raise AuthenticationConfigurationError(
                f"Missing required JWT authentication configuration: {', '.join(missing)}."
            )

        uses_hmac = any(alg in _HMAC_ALGORITHMS for alg in self.algorithms)
        uses_asym = any(alg in _ASYMMETRIC_ALGORITHMS for alg in self.algorithms)

        if uses_hmac and uses_asym:
            raise AuthenticationConfigurationError(
                "Do not mix symmetric (HS*) and asymmetric (RS*/ES*) JWT algorithms."
            )
        if uses_hmac:
            if len(self.hs256_secret.strip()) < MIN_HMAC_SECRET_LENGTH:
                raise AuthenticationConfigurationError(
                    f"AUTH_JWT_HS256_SECRET must be at least {MIN_HMAC_SECRET_LENGTH} characters."
                )
        if uses_asym:
            if not self.public_key and not self.jwks_url:
                raise AuthenticationConfigurationError(
                    "Asymmetric JWT verification requires AUTH_JWT_PUBLIC_KEY or AUTH_JWT_JWKS_URL."
                )
            if self.jwks_url and not self.jwks_url.lower().startswith("https://"):
                raise AuthenticationConfigurationError(
                    "AUTH_JWT_JWKS_URL must use https://."
                )


class JWTVerifier:
    """Strict, provider-independent JWT verifier backed by PyJWT."""

    def __init__(
        self,
        config: JWTAuthConfig | None = None,
        *,
        role_resolver: RoleResolver | None = None,
        jwks_client: PyJWKClient | None = None,
    ) -> None:
        self._config = config
        self._role_resolver = role_resolver
        self._jwks_client = jwks_client

    def _effective_config(self) -> JWTAuthConfig:
        cfg = JWTAuthConfig.from_settings() if self._config is None else self._config
        cfg.validate()
        return cfg

    def _get_jwks_client(self, cfg: JWTAuthConfig) -> PyJWKClient:
        if self._jwks_client is None:
            self._jwks_client = PyJWKClient(
                cfg.jwks_url,
                cache_jwk_set=True,
                lifespan=cfg.jwks_cache_ttl_seconds,
            )
        return self._jwks_client

    def _resolve_signing_key(self, token: str, cfg: JWTAuthConfig) -> Any:
        if any(alg in _HMAC_ALGORITHMS for alg in cfg.algorithms):
            return cfg.hs256_secret
        if cfg.public_key:
            return cfg.public_key
        try:
            signing_key = self._get_jwks_client(cfg).get_signing_key_from_jwt(token)
            return signing_key.key
        except PyJWKClientError as exc:
            raise AuthenticationError("Unable to verify token signing key.") from exc

    def verify_bearer_token(self, token: str) -> VerifiedPrincipal:
        cfg = self._effective_config()

        if not isinstance(token, str):
            raise AuthenticationError("Bearer token is required.")
        cleaned = token.strip()
        if not cleaned or len(cleaned) > MAX_JWT_TOKEN_LENGTH:
            raise AuthenticationError("Bearer token is missing or invalid.")

        try:
            header = jwt.get_unverified_header(cleaned)
        except InvalidTokenError as exc:
            raise AuthenticationError("Malformed JWT header.") from exc

        token_alg = str(header.get("alg", "")).upper()
        if not token_alg or token_alg == "NONE" or token_alg not in cfg.algorithms:
            raise AuthenticationError("Token signing algorithm is not allowed.")

        key = self._resolve_signing_key(cleaned, cfg)

        try:
            claims = jwt.decode(
                cleaned,
                key=key,
                algorithms=list(cfg.algorithms),
                audience=cfg.audience,
                issuer=cfg.issuer,
                leeway=cfg.leeway_seconds,
                options={
                    "verify_signature": True,
                    "verify_exp": True,
                    "verify_iss": True,
                    "verify_aud": True,
                    "require": ["exp", "iss", "aud"],
                },
            )
        except InvalidTokenError as exc:
            raise AuthenticationError("Invalid or expired authentication token.") from exc

        user_id_raw = _extract_claim(claims, cfg.claim_sub)
        if not isinstance(user_id_raw, str) or not user_id_raw.strip():
            raise AuthenticationError("Token is missing a valid subject claim.")
        user_id = user_id_raw.strip()

        workspace_raw = _extract_claim(claims, cfg.claim_workspace_id)
        if not isinstance(workspace_raw, str) or not workspace_raw.strip():
            raise AuthenticationError("Token is missing a valid workspace_id claim.")
        workspace_id = workspace_raw.strip()
        if len(workspace_id) > MAX_WORKSPACE_ID_LENGTH:
            raise AuthenticationError("Token workspace_id claim exceeds maximum length.")

        exp_raw = claims.get("exp")
        if not isinstance(exp_raw, (int, float)):
            raise AuthenticationError("Token expiration claim is invalid.")
        expires_at = datetime.fromtimestamp(float(exp_raw), tz=timezone.utc)

        raw_aud = claims.get("aud")
        if isinstance(raw_aud, str):
            audience = (raw_aud,)
        elif isinstance(raw_aud, list) and all(isinstance(x, str) for x in raw_aud):
            audience = tuple(raw_aud)
        else:
            raise AuthenticationError("Token audience claim is invalid.")

        token_id_raw = claims.get("jti")
        token_id = (
            token_id_raw.strip()
            if isinstance(token_id_raw, str) and token_id_raw.strip()
            else None
        )

        resolver = self._role_resolver or ClaimRoleResolver(cfg.claim_roles)
        roles = resolver.resolve_roles(
            claims=claims,
            user_id=user_id,
            workspace_id=workspace_id,
        )

        return VerifiedPrincipal(
            user_id=user_id,
            workspace_id=workspace_id,
            roles=roles,
            issuer=str(claims["iss"]),
            audience=audience,
            token_id=token_id,
            expires_at=expires_at,
            auth_source="jwt",
        )


def build_default_token_verifier(settings: Settings | None = None) -> JWTVerifier:
    """Create a ``JWTVerifier`` backed by runtime environment settings."""
    if settings is None:
        return JWTVerifier()
    return JWTVerifier(JWTAuthConfig.from_settings(settings))
