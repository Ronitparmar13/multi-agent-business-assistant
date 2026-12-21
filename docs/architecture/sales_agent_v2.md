# Sales Agent v2 & Phase 9 Production Integration Architecture

**Branch:** `feature/sales-agent-evals`
**Status:** API, JWT auth, security tables, Mailpit/PostgreSQL staging compose, and Sales Rep UI implemented. External IdP, managed PostgreSQL, and production SMTP credentials remain deployment prerequisites.

## 1. End-to-End Architecture

```mermaid
flowchart TD
    UI["Sales Rep UI (React + TS, memory-only Bearer JWT)"] -->|"Authorization: Bearer JWT"| MW["FastAPI Middleware (Request ID, 64 KiB cap, Security Headers, CORS)"]
    MW --> AUTH["JWTVerifier (PyJWT: sig, exp, iss, aud, alg allowlist)"]
    AUTH -->|"VerifiedPrincipal.to_actor_context(trusted=True)"| RL["DatabaseRateLimiter (rate_limit_buckets)"]
    RL --> API["/api/v1/sales Routes (strict extra='forbid' schemas)"]
    API --> WF["run_sales_lead_workflow() / email_drafts.py"]
    WF --> EXT["extract_lead() + deterministic validation"]
    WF --> SCR["completeness + qualification scoring (separate)"]
    WF --> DB[("PostgreSQL / SQLite: leads, follow_up_drafts, audit_logs, rate_limit_buckets")]
    WF --> LLM["Shared app.core.llm.generate_response(model=sales_draft_model)"]
    WF --> SMTP["SMTPEmailProvider (Mailpit staging / Secret-managed prod SMTP)"]
```

## 2. Security & Browser Model

- **Authentication:** `backend/app/core/auth.py` implements `TokenVerifier` (`JWTVerifier`) and `RoleResolver` (`ClaimRoleResolver`). Supports static PEM public key, HTTPS JWKS URL, or explicit HS* secret (>=32 chars); rejects `alg: none`, algorithm confusion, mixed HS*/RS*, expired tokens, and missing `sub`/`workspace_id`.
- **Fail-closed:** Unconfigured auth settings return `503`. Invalid/missing tokens return `401`. Insufficient roles return `403`. Cross-workspace resource IDs return `404` (or `403` on explicit workspace mismatch at service layer).
- **Browser Bearer-Token Model:** The frontend holds JWTs strictly in React memory (`useRef`), sends `Authorization: Bearer <token>` with `credentials: "omit"`, and does not use ambient cookies or `localStorage`. Because cookies are unused, CSRF tokens are not applicable to Bearer API calls; production deployments should still enforce strict CSP, HTTPS, short-lived tokens, and explicit `API_CORS_ORIGINS`.
- **Rate Limiting:** `DatabaseRateLimiter` persists atomic fixed-window counters in `rate_limit_buckets` across worker processes (no process-local memory dict). Pluggable `RateLimiter` protocol supports swapping in Redis later.
- **Audit Logging:** `audit_logs` records actor ID, roles, workspace, action, resource ID, outcome, request ID, and strictly sanitized non-PII metadata (strips keys containing `password`, `secret`, `token`, `authorization`, `api_key`, `body`, `query`, `email`, `phone`).

## 3. Outbox / Recovery Decision

**Decision:** Retain the existing guarded synchronous SMTP sender and expose `GET /api/v1/sales/follow-up-drafts/{draft_id}/delivery-status`.

**Rationale:** No background task queue or message broker (Redis/Celery/Temporal) exists in the repository today. Adding an in-process thread queue would introduce silent loss risks across restarts.

**Guarantees & Limitations:**
- Database check constraint `ck_follow_up_drafts_sent_has_delivery_proof` prevents `status='sent'` without `provider_message_id` and `sent_at`.
- `send_idempotency_key` blocks duplicate sends once `SENT` is persisted. **Exactly-once delivery is NOT guaranteed.**
- **SMTP/database crash window:** SMTP lacks two-phase commit. An SMTP server may accept an email (`DATA`) before the application successfully persists the `SENT` state. If the process crashes (or the database commit fails) in that interval, the email may have been delivered while the database does not show it as `SENT`.
- **Operational implication:** Operators must reconcile ambiguous delivery states against SMTP relay/provider logs (checking `Message-ID`, recipient, and timestamp) before retrying or resubmitting (`submit -> approve -> send`).
- **Future Outbox Blueprint:** Once a worker runtime is added, introduce `email_outbox` (`pending -> processing -> sent | failed`), `lease_expires_at`, `attempt_count` with bounded backoff, atomic `FOR UPDATE SKIP LOCKED` claims on PostgreSQL, and a reconciliation CLI for ambiguous outcomes.

## 4. Database Migrations & PostgreSQL Notes

- `20251216_0001_create_leads.py`
- `20251219_0002_add_follow_up_drafts_and_lead_idempotency.py`
- `20251219_0003_add_api_security_tables.py`

PostgreSQL driver: `psycopg[binary]` (`DATABASE_URL=postgresql+psycopg://...`). Non-SQLite engines enable `pool_pre_ping=True`.

## 5. Production Deployment Checklist (Still Required Externally)

1. Provision managed PostgreSQL 16+ and store `DATABASE_URL` in the secret manager; run `alembic -c alembic.ini upgrade head` as a release job.
2. Configure IdP (`AUTH_JWT_ISSUER`, `AUTH_JWT_AUDIENCE`, `AUTH_JWT_JWKS_URL` HTTPS URL or `AUTH_JWT_PUBLIC_KEY`, and claim mappings).
3. Configure production SMTP credentials (`SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_FROM_EMAIL`, `SMTP_USE_TLS=true`) via the secret manager.
4. Set `API_CORS_ORIGINS` to the exact production frontend origin(s) over HTTPS.
5. Set `NVIDIA_API_KEY` and review `SALES_DRAFT_MODEL` cost once provider billing metadata is available.
6. Add periodic cleanup job for expired `rate_limit_buckets` rows older than 24 hours.
