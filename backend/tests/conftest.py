from __future__ import annotations

import os

import pytest

os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")
os.environ.setdefault("NVIDIA_API_KEY", "")


@pytest.fixture
def memory_settings(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("DATABASE_URL", "sqlite:///:memory:")
    monkeypatch.setenv("NVIDIA_API_KEY", "")
    from app.core.config import clear_settings_cache
    from app.database.session import reset_engine

    clear_settings_cache()
    reset_engine()
    yield
    clear_settings_cache()
    reset_engine()


@pytest.fixture
def db_session(memory_settings):
    from app.database.models import Base
    from app.database.session import get_engine, get_session_factory

    engine = get_engine()
    Base.metadata.create_all(engine)
    session = get_session_factory()()
    try:
        yield session
    finally:
        session.close()
