"""Environment-backed settings. No secrets in source control."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.core.constants import (
    ANALYTICS_DEFAULT_MODEL,
    ANALYTICS_DEFAULT_SANDBOX_MODE,
    ANALYTICS_MAX_CELLS,
    ANALYTICS_MAX_CHART_POINTS,
    ANALYTICS_MAX_COLUMNS,
    ANALYTICS_MAX_EXECUTION_SECONDS,
    ANALYTICS_MAX_MEMORY_MB,
    ANALYTICS_MAX_OUTPUT_BYTES,
    ANALYTICS_MAX_RESULT_ROWS,
    ANALYTICS_MAX_ROWS,
    ANALYTICS_MAX_SHEETS,
    ANALYTICS_MAX_ZIP_RATIO,
    ANALYTICS_MAX_ZIP_UNCOMPRESSED_BYTES,
    MAX_UPLOAD_SIZE_MB,
    NVIDIA_DEFAULT_BASE_URL,
    SALES_NVIDIA_MODEL,
    SUPPORT_NVIDIA_MODEL,
)

# This file is <repo>/backend/app/core/config.py.
REPO_ROOT = Path(__file__).resolve().parents[3]
ENV_FILE = REPO_ROOT / ".env"


class Settings(BaseSettings):
    """Application settings loaded from environment variables and optional .env.

    Environment variables take priority over values from the .env file.
    The .env file is always looked up at the repository root, so commands
    behave the same from the repository root or from backend/.
    """

    model_config = SettingsConfigDict(
        env_file=ENV_FILE,
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    nvidia_api_key: str = Field(default="", description="NVIDIA_API_KEY")
    nvidia_base_url: str = Field(default=NVIDIA_DEFAULT_BASE_URL)
    nvidia_model: str = Field(default=SUPPORT_NVIDIA_MODEL)
    sales_draft_model: str = Field(default=SALES_NVIDIA_MODEL)
    analytics_model: str = Field(default=ANALYTICS_DEFAULT_MODEL)
    nvidia_temperature: float = Field(default=0.2, ge=0.0, le=2.0)
    nvidia_max_tokens: int = Field(default=1500, gt=0)
    nvidia_timeout: float = Field(default=120.0, gt=0)
    nvidia_max_retries: int = Field(default=2, ge=0)
    nvidia_enable_thinking: bool = Field(default=False)

    database_url: str = Field(default="sqlite:///./backend_app.db")

    # Provider-independent JWT authentication (fail-closed when unconfigured).
    auth_jwt_issuer: str = Field(default="")
    auth_jwt_audience: str = Field(default="")
    auth_jwt_algorithms: str = Field(default="RS256")
    auth_jwt_public_key: str = Field(default="")
    auth_jwt_jwks_url: str = Field(default="")
    auth_jwt_hs256_secret: str = Field(default="")
    auth_jwt_leeway_seconds: int = Field(default=30, ge=0, le=120)
    auth_jwks_cache_ttl_seconds: int = Field(default=300, ge=10, le=3600)
    auth_claim_sub: str = Field(default="sub")
    auth_claim_workspace_id: str = Field(default="workspace_id")
    auth_claim_roles: str = Field(default="roles")

    # Google OAuth 2.0 / OIDC (Authorization Code + PKCE, server-side HttpOnly sessions).
    google_oauth_client_id: str = Field(default="")
    google_oauth_client_secret: str = Field(default="")
    google_oauth_redirect_uri: str = Field(
        default="http://127.0.0.1:8000/api/v1/auth/callback/google"
    )
    oauth_frontend_redirect_url: str = Field(default="http://localhost:5173/")
    oauth_admin_emails: str = Field(default="")
    oauth_admin_default_workspace_id: str = Field(default="local-workspace")
    oauth_session_cookie_name: str = Field(default="maba_session")
    oauth_session_ttl_hours: int = Field(default=12, ge=1, le=168)
    oauth_cookie_secure: bool = Field(default=False)
    oauth_cookie_samesite: str = Field(default="lax")
    oauth_state_ttl_seconds: int = Field(default=600, ge=60, le=1800)

    # Support RAG retrieval mode: "auto", "chroma" (local PyTorch), or "lite" (512 MB cloud).
    support_retrieval_mode: str = Field(default="auto")

    # Admin Knowledge Base document upload settings.
    kb_storage_dir: str = Field(default=str(REPO_ROOT / "storage" / "uploads" / "kb"))
    kb_max_upload_size_mb: int = Field(default=15, ge=1, le=50)

    # API transport hardening.
    api_cors_origins: str = Field(default="")
    api_max_request_body_bytes: int = Field(default=65536, ge=1024, le=1048576)

    # Durable database-backed rate limiting.
    rate_limit_enabled: bool = Field(default=True)
    rate_limit_window_seconds: int = Field(default=60, ge=1, le=3600)
    rate_limit_lead_create_per_window: int = Field(default=30, ge=1, le=10000)
    rate_limit_draft_generate_per_window: int = Field(default=20, ge=1, le=10000)
    rate_limit_email_send_per_window: int = Field(default=10, ge=1, le=10000)
    rate_limit_analytics_upload_per_window: int = Field(default=15, ge=1, le=10000)
    rate_limit_analytics_query_per_window: int = Field(default=40, ge=1, le=10000)
    rate_limit_chat_per_window: int = Field(default=60, ge=1, le=10000)

    # Analytics Agent upload, dimension, output, and sandbox limits.
    analytics_storage_dir: str = Field(
        default=str(REPO_ROOT / "storage" / "uploads" / "analytics")
    )
    analytics_max_upload_size_mb: int = Field(
        default=MAX_UPLOAD_SIZE_MB, ge=1, le=200
    )
    analytics_max_rows: int = Field(default=ANALYTICS_MAX_ROWS, ge=10, le=1_000_000)
    analytics_max_columns: int = Field(default=ANALYTICS_MAX_COLUMNS, ge=2, le=2_000)
    analytics_max_cells: int = Field(default=ANALYTICS_MAX_CELLS, ge=100, le=20_000_000)
    analytics_max_sheets: int = Field(default=ANALYTICS_MAX_SHEETS, ge=1, le=100)
    analytics_max_zip_ratio: float = Field(
        default=ANALYTICS_MAX_ZIP_RATIO, ge=1.0, le=1_000.0
    )
    analytics_max_zip_uncompressed_bytes: int = Field(
        default=ANALYTICS_MAX_ZIP_UNCOMPRESSED_BYTES,
        ge=1024 * 1024,
        le=512 * 1024 * 1024,
    )
    analytics_max_result_rows: int = Field(
        default=ANALYTICS_MAX_RESULT_ROWS, ge=10, le=5_000
    )
    analytics_max_chart_points: int = Field(
        default=ANALYTICS_MAX_CHART_POINTS, ge=10, le=2_000
    )
    analytics_max_execution_seconds: int = Field(
        default=ANALYTICS_MAX_EXECUTION_SECONDS, ge=1, le=120
    )
    analytics_max_memory_mb: int = Field(
        default=ANALYTICS_MAX_MEMORY_MB, ge=128, le=4096
    )
    analytics_max_output_bytes: int = Field(
        default=ANALYTICS_MAX_OUTPUT_BYTES, ge=65_536, le=16 * 1024 * 1024
    )
    analytics_sandbox_mode: str = Field(default=ANALYTICS_DEFAULT_SANDBOX_MODE)
    analytics_sandbox_docker_image: str = Field(default="python:3.12-slim")
    analytics_cache_max_entries: int = Field(default=256, ge=0, le=4096)
    analytics_cache_ttl_seconds: int = Field(default=300, ge=0, le=86400)

    smtp_host: str = Field(default="")
    smtp_port: int = Field(default=587, ge=1, le=65535)
    smtp_username: str = Field(default="")
    smtp_password: str = Field(default="")
    smtp_from_email: str = Field(default="")
    smtp_use_tls: bool = Field(default=True)
    smtp_use_ssl: bool = Field(default=False)
    smtp_timeout: float = Field(default=30.0, gt=0)

    # HTTPS port-443 email APIs (recommended on Render Free where SMTP ports 25/465/587 are blocked).
    resend_api_key: str = Field(default="")
    resend_from_email: str = Field(default="onboarding@resend.dev")
    brevo_api_key: str = Field(default="")

    langsmith_api_key: str = Field(default="")
    langsmith_tracing: bool = Field(default=False)

    @field_validator(
        "nvidia_base_url",
        "nvidia_model",
        "sales_draft_model",
        "analytics_model",
        "analytics_storage_dir",
        "analytics_sandbox_mode",
        "database_url",
    )
    @classmethod
    def not_blank(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("must not be blank")
        if stripped.lower().startswith(("http://", "https://")):
            return stripped.rstrip("/")
        return stripped

    @field_validator("database_url")
    @classmethod
    def normalize_database_url(cls, value: str) -> str:
        stripped = value.strip()
        if stripped.startswith("postgres://"):
            return "postgresql+psycopg://" + stripped[len("postgres://") :]
        if stripped.startswith("postgresql://"):
            return "postgresql+psycopg://" + stripped[len("postgresql://") :]
        return stripped

    @field_validator("oauth_cookie_samesite")
    @classmethod
    def valid_cookie_samesite(cls, value: str) -> str:
        cleaned = value.strip().lower()
        if cleaned not in {"lax", "none", "strict"}:
            raise ValueError("oauth_cookie_samesite must be one of: lax, none, strict")
        return cleaned

    @field_validator("support_retrieval_mode")
    @classmethod
    def valid_support_retrieval_mode(cls, value: str) -> str:
        cleaned = value.strip().lower()
        if cleaned not in {"auto", "chroma", "lite"}:
            raise ValueError("support_retrieval_mode must be one of: auto, chroma, lite")
        return cleaned

    @field_validator("analytics_sandbox_mode")
    @classmethod
    def valid_sandbox_mode(cls, value: str) -> str:
        mode = value.strip().lower()
        if mode not in {"subprocess", "docker"}:
            raise ValueError("analytics_sandbox_mode must be 'subprocess' or 'docker'")
        return mode

    def require_nvidia_api_key(self) -> str:
        """Raise the same class of error Support RAG uses when the key is missing."""
        key = self.nvidia_api_key.strip()
        if not key:
            raise ValueError("NVIDIA_API_KEY is missing from .env file.")
        return key


@lru_cache
def get_settings() -> Settings:
    return Settings()


def clear_settings_cache() -> None:
    """Test helper so env changes are visible."""
    get_settings.cache_clear()
