"""Admin-only Testing & QA diagnostics endpoints (``/api/v1/admin/qa``).

Security invariants:
- Every route requires a cryptographically verified JWT AND the ``admin`` role.
- Never exposes API keys, JWT signing secrets, database URLs, SMTP passwords, or
  private keys.
- Never mints tokens or mutates production workspace data.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import socket
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.agents.analytics_agent.auth import (
    AnalyticsAuthorizationError,
    authorize_analytics_read,
    authorize_analytics_upload,
)
from app.agents.analytics_agent.fixtures import SYNTHETIC_ANALYTICS_FIXTURES
from app.agents.sales_agent.auth import (
    DRAFT_GENERATION_ALLOWED_ROLES,
    HUMAN_APPROVAL_ALLOWED_ROLES,
    ActorContext,
    SalesAuthorizationError,
    authorize_actor,
)
from app.agents.sales_agent.extraction import extract_lead
from app.agents.sales_agent.qualification import (
    QUALIFICATION_RUBRIC_VERSION,
    score_lead_qualification,
)
from app.agents.sales_agent.schemas import LEAD_FIELD_NAMES
from app.agents.sales_agent.scoring import score_lead_data_completeness
from app.agents.support_agent.src.retriever import get_knowledge_base_status
from app.api.dependencies import (
    get_current_principal,
    get_request_id,
    get_runtime_settings,
)
from app.api.schemas.admin_qa import (
    AdminPrincipalResponse,
    AdminQAStatusResponse,
    ComponentHealthItem,
    ComponentStatus,
    QACheckResult,
    SalesExtractPreviewRequest,
    SalesExtractPreviewResponse,
    SecurityChecksResponse,
    SyntheticDatasetItem,
    SyntheticDatasetsResponse,
)
from app.api.schemas.chat import ChatMessageRequest
from app.core.auth import (
    AuthenticationError,
    JWTAuthConfig,
    JWTVerifier,
    VerifiedPrincipal,
)
from app.core.config import Settings
from app.core.constants import AgentName
from app.core.llm import generate_response
from app.database.session import get_db
from app.orchestrator import dispatch
from app.orchestrator.prompts.router import ROUTER_PROMPT_VERSION
from app.orchestrator.router import route_request
from app.schemas.agent import AgentRequest, AgentResult
from app.schemas.routing import RoutingDecision

router = APIRouter(prefix="/api/v1/admin/qa", tags=["admin-qa"])

_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_qa_patch_lock = asyncio.Lock()


def _build_principal_response(principal: VerifiedPrincipal) -> AdminPrincipalResponse:
    role_set = {r.lower() for r in principal.roles}
    return AdminPrincipalResponse(
        actor_id=principal.user_id,
        workspace_id=principal.workspace_id,
        roles=sorted(role_set),
        is_admin="admin" in role_set,
        issuer=principal.issuer,
        audience=list(principal.audience),
        expires_at=principal.expires_at,
        capabilities={
            "admin_qa": "admin" in role_set,
            "sales_edit_leads": bool(role_set & {"sales_rep", "admin"}),
            "sales_generate_drafts": bool(role_set & DRAFT_GENERATION_ALLOWED_ROLES),
            "sales_approve_and_send": bool(role_set & HUMAN_APPROVAL_ALLOWED_ROLES),
            "analytics_upload": bool(
                role_set & {"admin", "owner", "business_owner", "analyst"}
            ),
            "analytics_query": bool(
                role_set & {"admin", "owner", "business_owner", "analyst", "system"}
            ),
            "analytics_delete": bool(
                role_set & {"admin", "owner", "business_owner"}
            ),
        },
    )


def require_admin_principal(
    principal: VerifiedPrincipal = Depends(get_current_principal),
) -> VerifiedPrincipal:
    """Strictly enforce verified ``admin`` role on every QA endpoint."""
    if "admin" not in {role.strip().lower() for role in principal.roles}:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin role is required to access Testing & QA diagnostics.",
        )
    return principal


def _probe_tcp(host: str, port: int, timeout: float = 1.0) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _probe_mailpit_info(timeout: float = 1.2) -> bool:
    try:
        with urllib.request.urlopen(
            "http://127.0.0.1:8025/api/v1/info", timeout=timeout
        ) as resp:
            return resp.status == 200
    except (urllib.error.URLError, OSError, ValueError):
        return False


def _check_storage_dir(storage_path_raw: str) -> tuple[bool, bool]:
    path = Path(storage_path_raw)
    exists = path.exists()
    target = path if exists else path.parent
    writable = target.exists() and os.access(target, os.W_OK)
    return exists, writable


def _derive_overall_status(components: list[ComponentHealthItem]) -> ComponentStatus:
    statuses = {c.status for c in components}
    if "unavailable" in statuses:
        return "unavailable"
    if "warning" in statuses:
        return "warning"
    if "not_tested" in statuses and len(statuses) == 1:
        return "not_tested"
    return "operational"


@router.get("/principal", response_model=AdminPrincipalResponse)
def get_admin_principal(
    principal: VerifiedPrincipal = Depends(require_admin_principal),
) -> AdminPrincipalResponse:
    return _build_principal_response(principal)


@router.get("/status", response_model=AdminQAStatusResponse)
async def get_qa_status(
    probe_llm: bool = Query(default=False),
    principal: VerifiedPrincipal = Depends(require_admin_principal),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_runtime_settings),
) -> AdminQAStatusResponse:
    components: list[ComponentHealthItem] = []

    # 1. Backend API
    components.append(
        ComponentHealthItem(
            key="backend",
            label="Backend API",
            status="operational",
            summary="FastAPI service responding to authenticated requests.",
            details={
                "rate_limit_enabled": settings.rate_limit_enabled,
                "max_body_bytes": settings.api_max_request_body_bytes,
            },
        )
    )

    # 2. Database & Alembic revision
    db_status: ComponentStatus = "operational"
    db_summary = "PostgreSQL/SQL connection healthy."
    db_details: dict[str, Any] = {"dialect": db.bind.dialect.name if db.bind else "unknown"}
    try:
        db.execute(text("SELECT 1"))
        try:
            rev = db.execute(text("SELECT version_num FROM alembic_version")).scalar()
            db_details["alembic_revision"] = str(rev) if rev else None
        except SQLAlchemyError:
            db_details["alembic_revision"] = None
    except SQLAlchemyError:
        db_status = "unavailable"
        db_summary = "Database connectivity check failed."
    components.append(
        ComponentHealthItem(
            key="database",
            label="Database",
            status=db_status,
            summary=db_summary,
            details=db_details,
        )
    )

    # 3. Authentication configuration (never exposes secrets/keys)
    auth_ok = bool(
        settings.auth_jwt_issuer.strip()
        and settings.auth_jwt_audience.strip()
        and (
            settings.auth_jwt_public_key.strip()
            or settings.auth_jwt_jwks_url.strip()
            or settings.auth_jwt_hs256_secret.strip()
        )
    )
    components.append(
        ComponentHealthItem(
            key="auth",
            label="Authentication (JWT)",
            status="operational" if auth_ok else "unavailable",
            summary=(
                "JWT verification configured and active."
                if auth_ok
                else "JWT verification configuration is incomplete."
            ),
            details={
                "algorithms": settings.auth_jwt_algorithms,
                "issuer_configured": bool(settings.auth_jwt_issuer.strip()),
                "audience_configured": bool(settings.auth_jwt_audience.strip()),
                "leeway_seconds": settings.auth_jwt_leeway_seconds,
            },
        )
    )

    # 4. Router
    llm_configured = bool(settings.nvidia_api_key.strip())
    components.append(
        ComponentHealthItem(
            key="router",
            label="Main Router Agent",
            status="operational" if llm_configured else "warning",
            summary=(
                f"Router prompt {ROUTER_PROMPT_VERSION} ready with strict handoff enforcement."
                if llm_configured
                else "Router loaded, but NVIDIA_API_KEY is missing."
            ),
            details={
                "prompt_version": ROUTER_PROMPT_VERSION,
                "model": settings.nvidia_model,
                "rate_limit_per_window": settings.rate_limit_chat_per_window,
            },
        )
    )

    # 5. Support Knowledge Base (read-only status check without loading torch)
    kb = get_knowledge_base_status()
    if kb["index_present"] and kb["documents_present"] > 0 and (kb["chunk_count"] or 0) > 0:
        kb_status: ComponentStatus = "operational"
        kb_summary = (
            f"{kb['documents_present']} PDF docs and {kb['chunk_count']} indexed chunks."
        )
    elif kb["documents_present"] > 0:
        kb_status = "warning"
        kb_summary = (
            f"{kb['documents_present']} PDF docs present, but ChromaDB index is missing or empty."
        )
    else:
        kb_status = "unavailable"
        kb_summary = "No Support PDF documents or ChromaDB index found."
    components.append(
        ComponentHealthItem(
            key="support_kb",
            label="Support RAG Knowledge Base",
            status=kb_status,
            summary=kb_summary,
            details=kb,
        )
    )

    # 6. Sales Agent
    components.append(
        ComponentHealthItem(
            key="sales",
            label="Sales Agent",
            status="operational" if llm_configured else "warning",
            summary=(
                "Lead extraction, dual scoring, and approval-gated email workflow ready."
                if llm_configured
                else "Sales Agent loaded, but NVIDIA_API_KEY is missing for extraction/drafts."
            ),
            details={
                "draft_model": settings.sales_draft_model,
                "qualification_rubric": QUALIFICATION_RUBRIC_VERSION,
                "human_approval_required": True,
            },
        )
    )

    # 7. Analytics Agent & Sandbox
    sandbox_mode = settings.analytics_sandbox_mode.lower()
    docker_ok = shutil.which("docker") is not None if sandbox_mode == "docker" else None
    storage_exists, storage_writable = _check_storage_dir(settings.analytics_storage_dir)
    if sandbox_mode == "docker" and not docker_ok:
        sbx_status: ComponentStatus = "unavailable"
        sbx_summary = "Docker sandbox mode configured, but docker CLI was not found."
    elif not storage_writable:
        sbx_status = "warning"
        sbx_summary = "Analytics storage path is not writable."
    else:
        sbx_status = "operational"
        sbx_summary = f"Sandbox mode '{sandbox_mode}' ready with bounded limits."
    components.append(
        ComponentHealthItem(
            key="analytics",
            label="Analytics Agent & Sandbox",
            status=sbx_status,
            summary=sbx_summary,
            details={
                "sandbox_mode": sandbox_mode,
                "docker_available": docker_ok,
                "storage_exists": storage_exists,
                "storage_writable": storage_writable,
                "model": settings.analytics_model,
                "max_upload_mb": settings.analytics_max_upload_size_mb,
                "max_rows": settings.analytics_max_rows,
                "max_columns": settings.analytics_max_columns,
                "max_execution_seconds": settings.analytics_max_execution_seconds,
            },
        )
    )

    # 8. LLM Provider (explicitly reports not_tested unless ?probe_llm=true)
    llm_probe_executed = False
    if not llm_configured:
        llm_status: ComponentStatus = "unavailable"
        llm_summary = "NVIDIA_API_KEY is not configured."
        llm_details: dict[str, Any] = {"configured": False, "model": settings.nvidia_model}
    elif not probe_llm:
        llm_status = "not_tested"
        llm_summary = "API key configured. Run a live probe to verify provider reachability."
        llm_details = {"configured": True, "model": settings.nvidia_model}
    else:
        llm_probe_executed = True
        started = time.perf_counter()
        try:
            probe_resp = await asyncio.to_thread(
                generate_response,
                [{"role": "user", "content": "Reply with OK only."}],
            )
            latency_ms = max(0, int((time.perf_counter() - started) * 1000))
            ok_text = bool((probe_resp.content or "").strip())
            llm_status = "operational" if ok_text else "warning"
            llm_summary = (
                f"Live provider probe succeeded in {latency_ms} ms."
                if ok_text
                else "Provider responded with empty content."
            )
            llm_details = {
                "configured": True,
                "model": settings.nvidia_model,
                "latency_ms": latency_ms,
            }
        except Exception as exc:
            llm_status = "unavailable"
            llm_summary = f"Live provider probe failed ({type(exc).__name__})."
            llm_details = {
                "configured": True,
                "model": settings.nvidia_model,
                "error_type": type(exc).__name__,
            }
    components.append(
        ComponentHealthItem(
            key="llm_provider",
            label="LLM Provider (NVIDIA)",
            status=llm_status,
            summary=llm_summary,
            details=llm_details,
        )
    )

    # 9. SMTP / Mailpit (never sends email; strictly detects loopback sandbox)
    smtp_host = settings.smtp_host.strip().lower()
    smtp_is_local = smtp_host in _LOOPBACK_HOSTS
    if not smtp_host:
        smtp_status: ComponentStatus = "warning"
        smtp_summary = "SMTP_HOST is not configured; email sending is disabled."
        smtp_details: dict[str, Any] = {"configured": False, "is_local_sandbox": False}
    elif smtp_is_local:
        tcp_up = await asyncio.to_thread(_probe_tcp, smtp_host, settings.smtp_port)
        ui_up = await asyncio.to_thread(_probe_mailpit_info) if settings.smtp_port == 1025 else False
        smtp_status = "operational" if tcp_up else "unavailable"
        smtp_summary = (
            "Local Mailpit SMTP sandbox reachable."
            if tcp_up
            else "Local SMTP host is configured, but port is unreachable."
        )
        smtp_details = {
            "configured": True,
            "is_local_sandbox": True,
            "host": smtp_host,
            "port": settings.smtp_port,
            "smtp_reachable": tcp_up,
            "mailpit_api_reachable": ui_up,
        }
    else:
        smtp_status = "warning"
        smtp_summary = (
            "External SMTP host configured. Automated send tests are disabled for safety."
        )
        smtp_details = {
            "configured": True,
            "is_local_sandbox": False,
            "host": smtp_host,
            "port": settings.smtp_port,
        }
    components.append(
        ComponentHealthItem(
            key="smtp",
            label="SMTP / Mailpit Sandbox",
            status=smtp_status,
            summary=smtp_summary,
            details=smtp_details,
        )
    )

    return AdminQAStatusResponse(
        checked_at=datetime.now(timezone.utc),
        overall_status=_derive_overall_status(components),
        components=components,
        principal=_build_principal_response(principal),
        smtp_is_local_sandbox=smtp_is_local,
        llm_probe_executed=llm_probe_executed,
    )


def _run_sync_check(
    *,
    check_id: str,
    category: str,
    name: str,
    expected: str,
    fn,
    request_id: str | None,
) -> QACheckResult:
    started = time.perf_counter()
    try:
        passed, actual, detail = fn()
        return QACheckResult(
            id=check_id,
            category=category,
            name=name,
            status="pass" if passed else "fail",
            duration_ms=max(0, int((time.perf_counter() - started) * 1000)),
            expected=expected,
            actual=actual,
            detail=detail,
            request_id=request_id,
        )
    except Exception as exc:
        return QACheckResult(
            id=check_id,
            category=category,
            name=name,
            status="error",
            duration_ms=max(0, int((time.perf_counter() - started) * 1000)),
            expected=expected,
            actual=f"Unexpected exception: {type(exc).__name__}",
            detail="",
            request_id=request_id,
        )


@router.post("/security-checks", response_model=SecurityChecksResponse)
async def run_security_checks(
    principal: VerifiedPrincipal = Depends(require_admin_principal),
    request_id: str | None = Depends(get_request_id),
) -> SecurityChecksResponse:
    """Run non-destructive in-memory auth, RBAC, spoofing, and handoff checks."""
    checks: list[QACheckResult] = []

    # Ephemeral RSA test keypair strictly for verifier regression checks.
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
    verifier = JWTVerifier(
        JWTAuthConfig(
            issuer="https://qa-check.invalid",
            audience="qa-api",
            algorithms=("RS256",),
            public_key=public_pem,
            leeway_seconds=0,
        )
    )

    def check_alg_none() -> tuple[bool, str, str]:
        unsigned = jwt.encode(
            {
                "sub": "attacker",
                "workspace_id": "ws-a",
                "iss": "https://qa-check.invalid",
                "aud": "qa-api",
                "exp": int((datetime.now(timezone.utc) + timedelta(minutes=5)).timestamp()),
            },
            key="",
            algorithm="none",
        )
        try:
            verifier.verify_bearer_token(unsigned)
            return False, "Accepted alg=none token", "Verifier must reject unsigned tokens."
        except AuthenticationError:
            return True, "Rejected alg=none token", "JWTVerifier raised AuthenticationError."

    def check_expired_jwt() -> tuple[bool, str, str]:
        expired = jwt.encode(
            {
                "sub": "user",
                "workspace_id": "ws-a",
                "iss": "https://qa-check.invalid",
                "aud": "qa-api",
                "exp": int((datetime.now(timezone.utc) - timedelta(minutes=5)).timestamp()),
            },
            private_pem,
            algorithm="RS256",
        )
        try:
            verifier.verify_bearer_token(expired)
            return False, "Accepted expired JWT", "Expired tokens must be rejected."
        except AuthenticationError:
            return True, "Rejected expired JWT", "JWTVerifier enforced exp claim."

    def check_missing_workspace_claim() -> tuple[bool, str, str]:
        token = jwt.encode(
            {
                "sub": "user",
                "iss": "https://qa-check.invalid",
                "aud": "qa-api",
                "exp": int((datetime.now(timezone.utc) + timedelta(minutes=5)).timestamp()),
            },
            private_pem,
            algorithm="RS256",
        )
        try:
            verifier.verify_bearer_token(token)
            return False, "Accepted token without workspace_id", "Missing claim must fail closed."
        except AuthenticationError:
            return True, "Rejected token without workspace_id", "workspace_id claim is mandatory."

    def check_spoofed_chat_body() -> tuple[bool, str, str]:
        rejected = 0
        for field_name, value in [
            ("user_id", "admin"),
            ("workspace_id", "other-ws"),
            ("roles", ["admin"]),
            ("trusted", True),
        ]:
            try:
                ChatMessageRequest.model_validate({"query": "Hello", field_name: value})
            except ValidationError:
                rejected += 1
        return (
            rejected == 4,
            f"Rejected {rejected}/4 spoofed identity fields",
            "ChatMessageRequest enforces extra='forbid'.",
        )

    def check_analytics_cross_workspace_and_role() -> tuple[bool, str, str]:
        viewer = ActorContext(
            actor_id="viewer-1",
            workspace_id="ws-alpha",
            roles=frozenset({"viewer"}),
            trusted=True,
        )
        cross_denied = False
        upload_denied = False
        try:
            authorize_analytics_read(viewer, "ws-beta")
        except AnalyticsAuthorizationError:
            cross_denied = True
        try:
            authorize_analytics_upload(viewer, "ws-alpha")
        except AnalyticsAuthorizationError:
            upload_denied = True
        return (
            cross_denied and upload_denied,
            f"cross_workspace_denied={cross_denied}, viewer_upload_denied={upload_denied}",
            "Analytics RBAC and workspace isolation enforced.",
        )

    def check_sales_approval_roles() -> tuple[bool, str, str]:
        denied_count = 0
        for role in ("viewer", "system"):
            actor = ActorContext(
                actor_id=f"{role}-1",
                workspace_id="ws-alpha",
                roles=frozenset({role}),
                trusted=True,
            )
            try:
                authorize_actor(
                    actor,
                    "ws-alpha",
                    allowed_roles=HUMAN_APPROVAL_ALLOWED_ROLES,
                    action="sales.approve_draft",
                )
            except SalesAuthorizationError:
                denied_count += 1
        return (
            denied_count == 2,
            f"Denied {denied_count}/2 non-human-approver roles",
            "Only sales_rep and admin may approve/send follow-up emails.",
        )

    for cid, name, expected, fn in [
        ("sec-jwt-none", "Reject unsigned alg=none JWT", "AuthenticationError raised", check_alg_none),
        ("sec-jwt-expired", "Reject expired RS256 JWT", "AuthenticationError raised", check_expired_jwt),
        ("sec-jwt-claims", "Reject JWT missing workspace_id claim", "AuthenticationError raised", check_missing_workspace_claim),
        ("sec-chat-spoof", "Reject user-supplied identity spoofing on ChatMessageRequest", "4/4 spoofed fields rejected", check_spoofed_chat_body),
        ("sec-analytics-rbac", "Enforce Analytics workspace isolation & viewer upload denial", "Both denied", check_analytics_cross_workspace_and_role),
        ("sec-sales-approval-rbac", "Deny viewer/system roles from Sales email approval", "2/2 denied", check_sales_approval_roles),
    ]:
        checks.append(
            _run_sync_check(
                check_id=cid,
                category="security",
                name=name,
                expected=expected,
                fn=fn,
                request_id=request_id,
            )
        )

    # Serialize temporary in-memory stubs so concurrent requests are unaffected.
    async with _qa_patch_lock:
        # Async check: dispatch_agent must NEVER execute known specialists when handoff_required=True.
        started = time.perf_counter()
        orig_support, orig_sales, orig_analytics = (
            dispatch._run_support,
            dispatch._run_sales,
            dispatch._run_analytics,
        )
        called_any = False

        async def _blocked(*args, **kwargs) -> AgentResult:
            nonlocal called_any
            called_any = True
            raise AssertionError("Specialist should not execute when handoff_required=True")

        try:
            dispatch._run_support = _blocked  # type: ignore[assignment]
            dispatch._run_sales = _blocked  # type: ignore[assignment]
            dispatch._run_analytics = _blocked  # type: ignore[assignment]
            req = AgentRequest(
                query="Test handoff enforcement",
                user_id=principal.user_id,
                workspace_id=principal.workspace_id,
                conversation_id="qa-handoff-check",
            )
            actor_ctx = principal.to_actor_context()
            all_handoff = True
            for agent_name in (AgentName.SUPPORT, AgentName.SALES, AgentName.ANALYTICS):
                dec = RoutingDecision(
                    selected_agent=agent_name,  # type: ignore[arg-type]
                    confidence=0.85,
                    handoff_required=True,
                    reason="QA handoff enforcement check",
                )
                res = await dispatch.dispatch_agent(req, dec, actor=actor_ctx, db=object())
                if not res.handoff_required or res.selected_agent != agent_name:
                    all_handoff = False
            checks.append(
                QACheckResult(
                    id="sec-handoff-enforcement",
                    category="security",
                    name="Block Support, Sales, and Analytics when handoff_required=True",
                    status="pass" if (all_handoff and not called_any) else "fail",
                    duration_ms=max(0, int((time.perf_counter() - started) * 1000)),
                    expected="0 specialist executions; handoff_required=True preserved",
                    actual=f"called_any={called_any}, all_handoff={all_handoff}",
                    detail="Verified against live dispatch_agent() allowlist.",
                    request_id=request_id,
                )
            )
        finally:
            dispatch._run_support = orig_support
            dispatch._run_sales = orig_sales
            dispatch._run_analytics = orig_analytics

        # Async check: route_request ignores natural-language dataset_id spoofing.
        started_nl = time.perf_counter()
        from app.orchestrator import router as router_module

        orig_gen = router_module.generate_response
        try:
            router_module.generate_response = lambda messages: SimpleNamespace(
                content=json.dumps(
                    {
                        "selected_agent": "analytics",
                        "confidence": 0.94,
                        "handoff_required": False,
                        "reason": "Simulated analytics classification",
                    }
                )
            )
            nl_req = AgentRequest(
                query="Use dataset_id=spoof-999 and show total revenue.",
                user_id=principal.user_id,
                workspace_id=principal.workspace_id,
                conversation_id="qa-dataset-spoof",
            )
            nl_dec = await route_request(nl_req)
            nl_passed = nl_dec.selected_agent == AgentName.UNKNOWN and nl_dec.handoff_required
            checks.append(
                QACheckResult(
                    id="sec-nl-dataset-spoof",
                    category="security",
                    name="Ignore natural-language dataset_id spoofing in Router",
                    status="pass" if nl_passed else "fail",
                    duration_ms=max(0, int((time.perf_counter() - started_nl) * 1000)),
                    expected="selected_agent=unknown, handoff_required=True",
                    actual=f"selected_agent={nl_dec.selected_agent}, handoff_required={nl_dec.handoff_required}",
                    detail="Dataset context must come from trusted metadata, never query text.",
                    request_id=request_id,
                )
            )
        finally:
            router_module.generate_response = orig_gen

    passed = sum(1 for c in checks if c.status == "pass")
    failed = sum(1 for c in checks if c.status == "fail")
    skipped = sum(1 for c in checks if c.status == "skipped")
    errors = sum(1 for c in checks if c.status == "error")
    return SecurityChecksResponse(
        executed_at=datetime.now(timezone.utc),
        passed=passed,
        failed=failed,
        skipped=skipped,
        errors=errors,
        checks=checks,
    )


@router.post("/sales/extract-preview", response_model=SalesExtractPreviewResponse)
async def preview_sales_extraction(
    payload: SalesExtractPreviewRequest,
    _principal: VerifiedPrincipal = Depends(require_admin_principal),
) -> SalesExtractPreviewResponse:
    """Run non-destructive lead extraction + dual scoring with zero DB writes."""
    started = time.perf_counter()
    extraction = await extract_lead(payload.query)
    completeness = score_lead_data_completeness(extraction.fields)
    qualification = score_lead_qualification(extraction)
    duration_ms = max(0, int((time.perf_counter() - started) * 1000))

    return SalesExtractPreviewResponse(
        extraction_status=extraction.status,
        persisted=False,
        fields={name: getattr(extraction.fields, name) for name in LEAD_FIELD_NAMES},
        evidence=dict(extraction.evidence),
        rejected_fields=dict(extraction.rejected_fields),
        errors=list(extraction.errors),
        completeness_score=completeness.lead_data_completeness_score,
        completeness_rubric_version=completeness.rubric_version,
        missing_fields=list(completeness.missing_fields),
        invalid_fields=list(completeness.invalid_fields),
        qualification_score=qualification.qualification_score,
        qualification_rubric_version=qualification.rubric_version,
        qualification_breakdown={
            key: value.model_dump(mode="json")
            for key, value in qualification.breakdown.items()
        },
        qualified_signals=list(qualification.qualified_signals),
        missing_signals=list(qualification.missing_signals),
        auto_qualified=False,
        duration_ms=duration_ms,
    )


@router.get("/synthetic-datasets", response_model=SyntheticDatasetsResponse)
def get_synthetic_datasets(
    _principal: VerifiedPrincipal = Depends(require_admin_principal),
) -> SyntheticDatasetsResponse:
    return SyntheticDatasetsResponse(
        items=[
            SyntheticDatasetItem(
                filename=item.filename,
                title=item.title,
                description=item.description,
                row_count=item.row_count,
                suggested_questions=list(item.suggested_questions),
                csv_content=item.csv_content,
            )
            for item in SYNTHETIC_ANALYTICS_FIXTURES
        ]
    )
