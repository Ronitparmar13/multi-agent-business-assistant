from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

import jwt
import pytest
from alembic import command
from alembic.config import Config
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
from sqlalchemy.exc import OperationalError

from app.agents.analytics_agent.auth import AnalyticsAuthorizationError
from app.agents.analytics_agent.cache import AnalyticsQueryCache, build_query_cache_key
from app.agents.analytics_agent.ingestion import store_dataset_file
from app.agents.analytics_agent.schemas import AnalysisPlan, SandboxResult
from app.agents.analytics_agent.service import (
    DatasetNotFoundError,
    QueryNotFoundError,
    export_query_result_csv,
    remove_dataset,
    upload_dataset,
)
from app.agents.sales_agent.auth import ActorContext
from app.core.auth import JWTAuthConfig, JWTVerifier
from app.core.config import Settings, clear_settings_cache
from app.database.models import AnalyticsDataset, AuditLog
from app.database.session import get_db, get_session_factory, reset_engine
from app.main import create_app
from app.tools.analytics.validation import (
    DatasetValidationError,
    resolve_workspace_storage_path,
    workspace_storage_subdir_name,
)

BACKEND_DIR = Path(__file__).resolve().parents[2]
ALEMBIC_INI = BACKEND_DIR / "alembic.ini"
ALEMBIC_DIR = BACKEND_DIR / "alembic"


def _rsa_keypair() -> tuple[bytes, str]:
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public_pem = private_key.public_key().public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    ).decode("utf-8")
    private_pem = private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )
    return private_pem, public_pem


def _all_stored_files(storage_dir: Path) -> list[Path]:
    if not storage_dir.exists():
        return []
    return [p for p in storage_dir.rglob("*") if p.is_file() or p.is_symlink()]


def _enable_logger(name: str):
    log = logging.getLogger(name)
    prev = log.disabled
    log.disabled = False
    return log, prev


@pytest.fixture
def tx_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_path = tmp_path / "analytics_tx.db"
    db_url = f"sqlite:///{db_path}"
    storage_dir = tmp_path / "uploads"
    private_pem, public_pem = _rsa_keypair()

    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("NVIDIA_API_KEY", "")
    clear_settings_cache()
    reset_engine()

    cfg = Config(str(ALEMBIC_INI))
    cfg.set_main_option("script_location", str(ALEMBIC_DIR))
    cfg.set_main_option("sqlalchemy.url", db_url)
    command.upgrade(cfg, "head")

    settings = Settings(
        _env_file=None,
        database_url=db_url,
        analytics_storage_dir=str(storage_dir),
        analytics_max_upload_size_mb=1,
        rate_limit_enabled=False,
        auth_jwt_issuer="https://idp.test",
        auth_jwt_audience="maba-api",
        auth_jwt_algorithms="RS256",
        auth_jwt_public_key=public_pem,
    )
    cache = AnalyticsQueryCache(max_entries=32, ttl_seconds=120)
    app = create_app(settings=settings, dispose_engine_on_shutdown=True)
    app.state.token_verifier = JWTVerifier(JWTAuthConfig.from_settings(settings))
    app.state.analytics_storage_dir = storage_dir
    app.state.analytics_query_cache = cache
    app.state.analytics_llm_fn = lambda msgs, *, model=None: AIMessage(
        content=json.dumps(
            {
                "intent_status": "ready",
                "operation": "aggregate",
                "aggregations": [{"func": "sum", "column": "revenue", "alias": "total_revenue"}],
                "confidence": 0.96,
            }
        )
    )

    def make_token(*, sub: str, workspace_id: str, roles: list[str]) -> str:
        now = datetime.now(timezone.utc)
        return jwt.encode(
            {
                "sub": sub,
                "workspace_id": workspace_id,
                "roles": roles,
                "iss": "https://idp.test",
                "aud": "maba-api",
                "iat": int(now.timestamp()),
                "exp": int((now + timedelta(minutes=30)).timestamp()),
            },
            private_pem,
            algorithm="RS256",
        )

    yield app, make_token, settings, storage_dir, cache

    clear_settings_cache()
    reset_engine()


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_upload_parsing_and_flush_failures_leave_no_orphans(
    tx_env,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    _, _, settings, storage_dir, _ = tx_env
    actor = ActorContext(
        actor_id="owner-1",
        workspace_id="ws-a",
        roles=frozenset({"business_owner"}),
        trusted=True,
    )

    # 1. Parsing failure writes zero files.
    with get_session_factory()() as db:
        with pytest.raises(DatasetValidationError):
            upload_dataset(
                db,
                actor=actor,
                filename="bad.csv",
                content=b"",
                settings=settings,
                storage_dir=storage_dir,
            )
    assert _all_stored_files(storage_dir) == []

    # 2. Persistence flush failure deletes stored file immediately.
    def _boom_create(*args, **kwargs):
        raise OperationalError("INSERT", {}, RuntimeError("disk full"))

    monkeypatch.setattr("app.agents.analytics_agent.service.create_dataset", _boom_create)
    with get_session_factory()() as db:
        with pytest.raises(OperationalError):
            upload_dataset(
                db,
                actor=actor,
                filename="good.csv",
                content=b"region,revenue\nNorth,100\n",
                settings=settings,
                storage_dir=storage_dir,
            )
    assert _all_stored_files(storage_dir) == []

    # 3. Flush failure + cleanup failure logs warning and still raises original DB error.
    monkeypatch.setattr(
        "app.agents.analytics_agent.service.delete_stored_dataset_file",
        lambda *a, **kw: (_ for _ in ()).throw(PermissionError("readonly fs")),
    )
    svc_log, prev = _enable_logger("app.agents.analytics_agent.service")
    try:
        with caplog.at_level(logging.WARNING, logger="app.agents.analytics_agent.service"):
            with get_session_factory()() as db:
                with pytest.raises(OperationalError):
                    upload_dataset(
                        db,
                        actor=actor,
                        filename="good2.csv",
                        content=b"region,revenue\nNorth,100\n",
                        settings=settings,
                        storage_dir=storage_dir,
                        request_id="req-orphan-warn",
                    )
    finally:
        svc_log.disabled = prev
    assert "analytics.dataset.orphan_cleanup_failed" in caplog.text
    assert "req-orphan-warn" in caplog.text


def test_upload_commit_failures_absent_committed_and_ambiguous(
    tx_env,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    app, make_token, _, storage_dir, _ = tx_env
    tok = make_token(sub="owner-1", workspace_id="ws-a", roles=["business_owner"])
    client = TestClient(app)

    # Case A: Commit fails BEFORE committing (row confirmed absent) -> file MUST be deleted.
    def _fail_before_commit_db():
        session = get_session_factory()()
        def _bad_commit():
            raise OperationalError("COMMIT", {}, RuntimeError("serialization error"))
        session.commit = _bad_commit  # type: ignore[method-assign]
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = _fail_before_commit_db
    try:
        res_a = client.post(
            "/api/v1/analytics/datasets",
            headers=_auth(tok),
            files={"file": ("absent.csv", b"region,revenue\nNorth,100\n", "text/csv")},
        )
    finally:
        app.dependency_overrides.clear()

    assert res_a.status_code == 503
    assert _all_stored_files(storage_dir) == []
    with get_session_factory()() as check_db:
        assert check_db.query(AnalyticsDataset).count() == 0

    # Case B: Commit actually succeeded on server, then dropped -> row IS present, file MUST stay!
    def _fail_after_commit_db():
        session = get_session_factory()()
        real_commit = session.commit
        def _drop_after_commit():
            real_commit()
            raise OperationalError("COMMIT", {}, RuntimeError("socket dropped after commit"))
        session.commit = _drop_after_commit  # type: ignore[method-assign]
        try:
            yield session
        finally:
            session.close()

    svc_log, prev = _enable_logger("app.agents.analytics_agent.service")
    app.dependency_overrides[get_db] = _fail_after_commit_db
    try:
        with caplog.at_level(logging.WARNING, logger="app.agents.analytics_agent.service"):
            res_b = client.post(
                "/api/v1/analytics/datasets",
                headers=_auth(tok),
                files={"file": ("committed.csv", b"region,revenue\nSouth,200\n", "text/csv")},
            )
    finally:
        app.dependency_overrides.clear()
        svc_log.disabled = prev

    assert res_b.status_code == 503
    files_after_b = _all_stored_files(storage_dir)
    assert len(files_after_b) == 1
    with get_session_factory()() as check_db:
        rows = check_db.query(AnalyticsDataset).all()
        assert len(rows) == 1
        assert files_after_b[0].name == rows[0].storage_key
    assert "outcome=present" in caplog.text

    # Case C: Commit fails AND verification state is unknown -> file MUST stay!
    monkeypatch.setattr(
        "app.agents.analytics_agent.service.verify_upload_commit_state",
        lambda *a, **kw: "unknown",
    )
    caplog.clear()
    svc_log, prev = _enable_logger("app.agents.analytics_agent.service")
    app.dependency_overrides[get_db] = _fail_before_commit_db
    try:
        with caplog.at_level(logging.WARNING, logger="app.agents.analytics_agent.service"):
            res_c = client.post(
                "/api/v1/analytics/datasets",
                headers=_auth(tok),
                files={"file": ("unknown.csv", b"region,revenue\nWest,300\n", "text/csv")},
            )
    finally:
        app.dependency_overrides.clear()
        svc_log.disabled = prev

    assert res_c.status_code == 503
    assert len(_all_stored_files(storage_dir)) == 2  # Case B + Case C preserved!
    assert "outcome=unknown" in caplog.text


def test_delete_commit_failure_preserves_file_and_cache(tx_env) -> None:
    app, make_token, settings, storage_dir, cache = tx_env
    tok = make_token(sub="owner-1", workspace_id="ws-a", roles=["business_owner"])
    client = TestClient(app)

    up = client.post(
        "/api/v1/analytics/datasets",
        headers=_auth(tok),
        files={"file": ("keepme.csv", b"region,revenue\nNorth,500\n", "text/csv")},
    )
    assert up.status_code == 201
    dataset_id = up.json()["id"]
    files = _all_stored_files(storage_dir)
    assert len(files) == 1

    # Seed query cache entry for this dataset.
    cache_key = build_query_cache_key(
        workspace_id="ws-a",
        dataset_id=dataset_id,
        content_sha256=up.json()["content_sha256"],
        sheet_name=None,
        plan=AnalysisPlan(operation="summary"),
        table_page=1,
        table_page_size=25,
        max_result_rows=500,
        max_chart_points=200,
    )
    cache.set(cache_key, SandboxResult(ok=True, summary="cached"), workspace_id="ws-a", dataset_id=dataset_id)

    # Fail DB commit during DELETE -> file & cache MUST remain intact, dataset still ready!
    def _fail_delete_commit_db():
        session = get_session_factory()()
        def _bad_commit():
            raise OperationalError("COMMIT", {}, RuntimeError("db unavailable"))
        session.commit = _bad_commit  # type: ignore[method-assign]
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = _fail_delete_commit_db
    try:
        del_res = client.delete(f"/api/v1/analytics/datasets/{dataset_id}", headers=_auth(tok))
    finally:
        app.dependency_overrides.clear()

    assert del_res.status_code == 503
    assert files[0].exists()
    assert cache.get(cache_key, workspace_id="ws-a", dataset_id=dataset_id) is not None
    assert client.get(f"/api/v1/analytics/datasets/{dataset_id}", headers=_auth(tok)).status_code == 200

    # Also verify direct service call remove_dataset(commit=True) preserves file on commit failure.
    actor = ActorContext(
        actor_id="owner-1",
        workspace_id="ws-a",
        roles=frozenset({"business_owner"}),
        trusted=True,
    )
    with get_session_factory()() as db:
        db.commit = lambda: (_ for _ in ()).throw(OperationalError("COMMIT", {}, RuntimeError("fail")))  # type: ignore[method-assign]
        with pytest.raises(OperationalError):
            remove_dataset(
                db,
                actor=actor,
                dataset_id=dataset_id,
                settings=settings,
                storage_dir=storage_dir,
                cache=cache,
                commit=True,
            )
    assert files[0].exists()
    assert cache.get(cache_key, workspace_id="ws-a", dataset_id=dataset_id) is not None


def test_delete_file_failure_keeps_dataset_inaccessible_and_records_cleanup_audit(
    tx_env,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    app, make_token, _, storage_dir, cache = tx_env
    tok = make_token(sub="owner-1", workspace_id="ws-a", roles=["business_owner"])
    client = TestClient(app)

    up = client.post(
        "/api/v1/analytics/datasets",
        headers=_auth(tok),
        files={"file": ("locked.csv", b"region,revenue\nNorth,500\n", "text/csv")},
    )
    dataset_id = up.json()["id"]
    q_res = client.post(
        f"/api/v1/analytics/datasets/{dataset_id}/queries",
        headers=_auth(tok),
        json={"question": "Total revenue?"},
    )
    assert q_res.status_code == 200
    query_id = q_res.json()["query_id"]

    monkeypatch.setattr(
        "app.agents.analytics_agent.service.delete_stored_dataset_file",
        lambda *a, **kw: (_ for _ in ()).throw(PermissionError("file busy")),
    )
    svc_log, prev = _enable_logger("app.agents.analytics_agent.service")
    try:
        with caplog.at_level(logging.WARNING, logger="app.agents.analytics_agent.service"):
            del_res = client.delete(
                f"/api/v1/analytics/datasets/{dataset_id}",
                headers={**_auth(tok), "X-Request-ID": "req-del-cleanup"},
            )
    finally:
        svc_log.disabled = prev

    assert del_res.status_code == 200
    assert del_res.json()["status"] == "deleted"
    # Dataset, query detail, and CSV export MUST all be inaccessible (404).
    assert client.get(f"/api/v1/analytics/datasets/{dataset_id}", headers=_auth(tok)).status_code == 404
    assert client.get(f"/api/v1/analytics/datasets/{dataset_id}/queries/{query_id}", headers=_auth(tok)).status_code == 404
    assert client.get(f"/api/v1/analytics/datasets/{dataset_id}/queries/{query_id}/export", headers=_auth(tok)).status_code == 404
    # Structured warning & persisted pending cleanup audit record exist for retry.
    assert "analytics.dataset.file_cleanup_pending" in caplog.text
    assert "req-del-cleanup" in caplog.text
    with get_session_factory()() as db:
        cleanup_audit = (
            db.query(AuditLog)
            .filter(
                AuditLog.action == "analytics.dataset.file_cleanup",
                AuditLog.resource_id == dataset_id,
                AuditLog.outcome == "pending",
            )
            .one()
        )
        assert cleanup_audit.details is not None
        assert cleanup_audit.details["dataset_id"] == dataset_id
        assert cleanup_audit.details["file_type"] == "csv"
        assert cleanup_audit.details["storage_key"].endswith(".csv")
        assert cleanup_audit.details["error_type"] == "PermissionError"


def test_export_query_csv_enforces_workspace_ownership_role_and_deleted_dataset(tx_env) -> None:
    app, make_token, _, _, _ = tx_env
    tok_a = make_token(sub="owner-a", workspace_id="ws-a", roles=["business_owner"])
    tok_b = make_token(sub="owner-b", workspace_id="ws-b", roles=["business_owner"])
    client = TestClient(app)

    ds_a1 = client.post(
        "/api/v1/analytics/datasets",
        headers=_auth(tok_a),
        files={"file": ("a1.csv", b"region,revenue\nNorth,100\n", "text/csv")},
    ).json()["id"]
    ds_a2 = client.post(
        "/api/v1/analytics/datasets",
        headers=_auth(tok_a),
        files={"file": ("a2.csv", b"region,revenue\nSouth,200\n", "text/csv")},
    ).json()["id"]
    q_a1 = client.post(
        f"/api/v1/analytics/datasets/{ds_a1}/queries",
        headers=_auth(tok_a),
        json={"question": "Total revenue?"},
    ).json()["query_id"]

    # Wrong workspace -> 404
    assert client.get(f"/api/v1/analytics/datasets/{ds_a1}/queries/{q_a1}/export", headers=_auth(tok_b)).status_code == 404
    # Mismatched dataset_id (same workspace) -> 404
    assert client.get(f"/api/v1/analytics/datasets/{ds_a2}/queries/{q_a1}/export", headers=_auth(tok_a)).status_code == 404

    with get_session_factory()() as db:
        # Unauthorized role -> AnalyticsAuthorizationError
        with pytest.raises(AnalyticsAuthorizationError):
            export_query_result_csv(
                db,
                actor=ActorContext(actor_id="rep", workspace_id="ws-a", roles=frozenset({"sales_rep"}), trusted=True),
                dataset_id=ds_a1,
                query_id=q_a1,
            )
        # Mismatched dataset -> QueryNotFoundError
        with pytest.raises(QueryNotFoundError):
            export_query_result_csv(
                db,
                actor=ActorContext(actor_id="owner-a", workspace_id="ws-a", roles=frozenset({"business_owner"}), trusted=True),
                dataset_id=ds_a2,
                query_id=q_a1,
            )
        # Soft-delete ds_a1 -> DatasetNotFoundError
        remove_dataset(
            db,
            actor=ActorContext(actor_id="owner-a", workspace_id="ws-a", roles=frozenset({"business_owner"}), trusted=True),
            dataset_id=ds_a1,
            commit=True,
        )
        with pytest.raises(DatasetNotFoundError):
            export_query_result_csv(
                db,
                actor=ActorContext(actor_id="owner-a", workspace_id="ws-a", roles=frozenset({"business_owner"}), trusted=True),
                dataset_id=ds_a1,
                query_id=q_a1,
            )


def test_storage_path_validation_blocks_trailing_newline_and_internal_symlinks(tmp_path: Path) -> None:
    storage_dir = tmp_path / "storage"
    key_1, _ = store_dataset_file(storage_dir, "ws-a", "csv", b"a,b\n1,2\n")
    key_2, _ = store_dataset_file(storage_dir, "ws-a", "csv", b"a,b\n3,4\n")
    store_dataset_file(storage_dir, "ws-b", "csv", b"secret\n")

    # 1. Trailing newline bypass rejected (\Z instead of $)
    with pytest.raises(DatasetValidationError) as exc:
        resolve_workspace_storage_path(storage_dir, "ws-a", f"{key_1}\n")
    assert exc.value.code == "path_traversal"

    # 2. Intra-workspace symlink pointing to another file in SAME ws_dir rejected
    ws_a_dir = storage_dir.resolve() / workspace_storage_subdir_name("ws-a")
    target_1 = ws_a_dir / key_1
    target_2 = ws_a_dir / key_2
    target_1.unlink()
    os.symlink(target_2, target_1)
    with pytest.raises(DatasetValidationError) as exc:
        resolve_workspace_storage_path(storage_dir, "ws-a", key_1)
    assert exc.value.code == "path_traversal"

    # 3. Workspace-directory symlink pointing to ws-b INSIDE base_dir rejected
    ws_b_dir = storage_dir.resolve() / workspace_storage_subdir_name("ws-b")
    ws_c_dir = storage_dir.resolve() / workspace_storage_subdir_name("ws-c")
    os.symlink(ws_b_dir, ws_c_dir)
    with pytest.raises(DatasetValidationError) as exc:
        resolve_workspace_storage_path(storage_dir, "ws-c", key_2)
    assert exc.value.code == "path_traversal"
