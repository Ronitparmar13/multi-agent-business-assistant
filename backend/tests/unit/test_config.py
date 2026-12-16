from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.core.config import (
    ENV_FILE,
    REPO_ROOT,
    Settings,
    clear_settings_cache,
    get_settings,
)
from app.core.constants import NVIDIA_DEFAULT_BASE_URL, SUPPORT_NVIDIA_MODEL
from app.core.llm import generate_response, reset_nvidia_client


def test_settings_defaults_match_support_rag(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("NVIDIA_API_KEY", raising=False)
    monkeypatch.delenv("NVIDIA_MODEL", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    clear_settings_cache()
    settings = Settings(_env_file=None)
    assert settings.nvidia_model == SUPPORT_NVIDIA_MODEL
    assert settings.nvidia_base_url == NVIDIA_DEFAULT_BASE_URL
    assert settings.nvidia_temperature == 0.2
    assert settings.nvidia_max_tokens == 1500
    assert settings.nvidia_timeout == 120.0
    assert settings.nvidia_max_retries == 2
    assert settings.nvidia_api_key == ""


def test_settings_load_from_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NVIDIA_API_KEY", "test-key-not-real")
    monkeypatch.setenv("NVIDIA_MODEL", "nvidia/test-model")
    monkeypatch.setenv("DATABASE_URL", "sqlite:///:memory:")
    clear_settings_cache()
    settings = get_settings()
    assert settings.nvidia_api_key == "test-key-not-real"
    assert settings.nvidia_model == "nvidia/test-model"
    assert settings.database_url == "sqlite:///:memory:"
    clear_settings_cache()


def test_blank_model_is_rejected() -> None:
    with pytest.raises(ValidationError):
        Settings(nvidia_model="   ")


def test_blank_database_url_is_rejected() -> None:
    with pytest.raises(ValidationError):
        Settings(database_url="   ")


def test_whitespace_http_urls_are_stripped_and_normalised() -> None:
    settings = Settings(
        nvidia_base_url="  https://integrate.api.nvidia.com/v1/  ",
        database_url="  sqlite:///:memory:  ",
        _env_file=None,
    )
    assert settings.nvidia_base_url == "https://integrate.api.nvidia.com/v1"
    assert settings.database_url == "sqlite:///:memory:"


def test_env_file_is_repository_root_and_cwd_independent(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    assert ENV_FILE.is_absolute()
    assert ENV_FILE == REPO_ROOT / ".env"
    assert Settings.model_config["env_file"] == ENV_FILE
    monkeypatch.chdir(tmp_path)
    assert Settings.model_config["env_file"] == REPO_ROOT / ".env"


def test_environment_variables_take_priority_over_dotenv(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    dotenv_file = tmp_path / ".env"
    dotenv_file.write_text(
        "NVIDIA_MODEL=nvidia/from-dotenv\nNVIDIA_API_KEY=dotenv-key\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("NVIDIA_MODEL", "nvidia/from-env")
    monkeypatch.delenv("NVIDIA_API_KEY", raising=False)
    settings = Settings(_env_file=dotenv_file)
    assert settings.nvidia_model == "nvidia/from-env"
    assert settings.nvidia_api_key == "dotenv-key"


def test_generate_response_requires_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NVIDIA_API_KEY", "")
    clear_settings_cache()
    reset_nvidia_client()
    with pytest.raises(ValueError, match="NVIDIA_API_KEY is missing"):
        generate_response([{"role": "user", "content": "hello"}])
    clear_settings_cache()
    reset_nvidia_client()
