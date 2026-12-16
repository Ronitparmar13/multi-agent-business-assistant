"""Environment-backed settings. No secrets in source control."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.core.constants import NVIDIA_DEFAULT_BASE_URL, SUPPORT_NVIDIA_MODEL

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
    nvidia_temperature: float = Field(default=0.2, ge=0.0, le=2.0)
    nvidia_max_tokens: int = Field(default=1500, gt=0)
    nvidia_timeout: float = Field(default=120.0, gt=0)
    nvidia_max_retries: int = Field(default=2, ge=0)
    nvidia_enable_thinking: bool = Field(default=False)

    database_url: str = Field(default="sqlite:///./backend_app.db")

    langsmith_api_key: str = Field(default="")
    langsmith_tracing: bool = Field(default=False)

    @field_validator("nvidia_base_url", "nvidia_model", "database_url")
    @classmethod
    def not_blank(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("must not be blank")
        if stripped.lower().startswith(("http://", "https://")):
            return stripped.rstrip("/")
        return stripped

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
