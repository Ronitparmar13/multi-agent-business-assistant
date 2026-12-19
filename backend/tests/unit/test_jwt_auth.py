from __future__ import annotations

import base64
import json
import time

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from app.core.auth import (
    AuthenticationConfigurationError,
    AuthenticationError,
    JWTAuthConfig,
    JWTVerifier,
)


def _generate_rsa_pair() -> tuple[str, str]:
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
    return priv_pem, pub_pem


def _sign(private_pem: str, claims: dict, *, algorithm: str = "RS256") -> str:
    return jwt.encode(claims, private_pem, algorithm=algorithm)


def _base_claims(**overrides) -> dict:
    now = int(time.time())
    data = {
        "sub": "user-123",
        "workspace_id": "ws-alpha",
        "roles": ["sales_rep"],
        "iss": "https://issuer.example.test",
        "aud": "sales-api",
        "iat": now,
        "exp": now + 300,
        "jti": "tok-1",
    }
    data.update(overrides)
    return data


def test_valid_rs256_token_verifies_and_builds_trusted_actor() -> None:
    priv, pub = _generate_rsa_pair()
    cfg = JWTAuthConfig(
        issuer="https://issuer.example.test",
        audience="sales-api",
        algorithms=("RS256",),
        public_key=pub,
    )
    verifier = JWTVerifier(cfg)
    principal = verifier.verify_bearer_token(_sign(priv, _base_claims()))

    assert principal.user_id == "user-123"
    assert principal.workspace_id == "ws-alpha"
    assert principal.roles == frozenset({"sales_rep"})
    assert principal.token_id == "tok-1"

    actor = principal.to_actor_context()
    assert actor.trusted is True
    assert actor.actor_id == "user-123"
    assert actor.workspace_id == "ws-alpha"
    assert actor.roles == frozenset({"sales_rep"})


def test_nested_roles_claim_and_custom_role_resolver() -> None:
    priv, pub = _generate_rsa_pair()
    cfg = JWTAuthConfig(
        issuer="https://issuer.example.test",
        audience="sales-api",
        algorithms=("RS256",),
        public_key=pub,
        claim_roles="realm_access.roles",
    )
    token = _sign(
        priv,
        _base_claims(
            roles=None,
            realm_access={"roles": ["SALES_REP", "viewer"]},
        ),
    )
    principal = JWTVerifier(cfg).verify_bearer_token(token)
    assert principal.roles == frozenset({"sales_rep", "viewer"})

    class ServerSideMembershipResolver:
        def resolve_roles(self, *, claims, user_id, workspace_id):
            return frozenset({"admin"}) if user_id == "user-123" else frozenset()

    resolved = JWTVerifier(
        cfg,
        role_resolver=ServerSideMembershipResolver(),
    ).verify_bearer_token(token)
    assert resolved.roles == frozenset({"admin"})


def test_invalid_signature_expired_issuer_audience_and_alg_none_fail_closed() -> None:
    priv, pub = _generate_rsa_pair()
    other_priv, _ = _generate_rsa_pair()
    cfg = JWTAuthConfig(
        issuer="https://issuer.example.test",
        audience="sales-api",
        algorithms=("RS256",),
        public_key=pub,
        leeway_seconds=0,
    )
    verifier = JWTVerifier(cfg)

    bad_tokens = [
        "",
        "not-a-jwt",
        _sign(other_priv, _base_claims()),  # wrong key
        _sign(priv, _base_claims(exp=int(time.time()) - 10)),  # expired
        _sign(priv, _base_claims(iss="https://evil.example.test")),  # wrong issuer
        _sign(priv, _base_claims(aud="other-api")),  # wrong audience
        _sign(priv, _base_claims(sub="   ")),  # blank sub
        _sign(priv, _base_claims(workspace_id="")),  # blank workspace
        _sign(priv, _base_claims(workspace_id="w" * 65)),  # over max length
        jwt.encode(_base_claims(), "x" * 40, algorithm="HS256"),  # alg confusion
    ]

    # Hand-crafted alg=none token
    hdr = base64.urlsafe_b64encode(json.dumps({"alg": "none", "typ": "JWT"}).encode()).rstrip(b"=").decode()
    pld = base64.urlsafe_b64encode(json.dumps(_base_claims()).encode()).rstrip(b"=").decode()
    bad_tokens.append(f"{hdr}.{pld}.")

    for token in bad_tokens:
        with pytest.raises(AuthenticationError):
            verifier.verify_bearer_token(token)


def test_auth_config_validation_rejects_unsafe_or_missing_settings() -> None:
    with pytest.raises(AuthenticationConfigurationError):
        JWTAuthConfig(issuer="", audience="sales-api", algorithms=("RS256",)).validate()

    with pytest.raises(AuthenticationConfigurationError, match="PUBLIC_KEY"):
        JWTAuthConfig(
            issuer="https://iss",
            audience="sales-api",
            algorithms=("RS256",),
        ).validate()

    with pytest.raises(AuthenticationConfigurationError, match="https://"):
        JWTAuthConfig(
            issuer="https://iss",
            audience="sales-api",
            algorithms=("RS256",),
            jwks_url="http://insecure.example/jwks.json",
        ).validate()

    with pytest.raises(AuthenticationConfigurationError, match="mix"):
        JWTAuthConfig(
            issuer="https://iss",
            audience="sales-api",
            algorithms=("RS256", "HS256"),
            public_key="pem",
            hs256_secret="s" * 40,
        ).validate()

    with pytest.raises(AuthenticationConfigurationError, match="32"):
        JWTAuthConfig(
            issuer="https://iss",
            audience="sales-api",
            algorithms=("HS256",),
            hs256_secret="too-short",
        ).validate()
