# Sales Agent (v2 + Phase 9 Integration)

End-to-end Sales Agent implementation for **WeIntern Team 2 — Multi-Agent AI Business Assistant**.

> **Status note:** Sales extraction, deterministic validation, dual scoring, PostgreSQL/SQLite migrations, provider-independent JWT authentication, versioned FastAPI routes (`/api/v1/sales/...`), DB-backed rate limiting, audit logging, guarded SMTP delivery, and the Sales Rep React UI are implemented. **Production deployment still requires external IdP JWT keys/JWKS, managed PostgreSQL credentials, and production SMTP credentials via a deployment secret manager.**

---

## 1. Architecture Summary

| Layer | Module | Responsibility |
|---|---|---|
| FastAPI App & Middleware | `backend/app/main.py` | Lifespan, `/health/live`, `/health/ready`, request ID, 64 KiB body cap, security headers, strict CORS |
| JWT Auth & Principal | `backend/app/core/auth.py` | Provider-independent signature/exp/iss/aud/alg verification; `VerifiedPrincipal.to_actor_context()` |
| Rate Limit & Audit | `backend/app/core/security.py` | DB-backed multi-process `DatabaseRateLimiter`, sanitized `record_audit_event()` |
| Sales HTTP API | `backend/app/api/routes/sales.py`, `schemas/sales.py`, `dependencies.py` | Strict `extra="forbid"` request models, workspace/role guards, explicit HTTP status codes |
| Extraction & Validation | `extraction.py`, `schemas.py` | Unchanged approved extraction + deterministic validation |
| Dual Scoring | `scoring.py`, `qualification.py` | Separate completeness (`lead_data_completeness_v1`) and evidence-backed qualification (`lead_qualification_v1`) |
| Workflow & Auth | `auth.py`, `workflow.py` | Fail-closed `DefaultTrustedAuthorizer`, idempotent lead persistence, savepoint safety |
| Drafts & Delivery | `email_drafts.py`, `email_provider.py` | Grounded draft generation (shared NVIDIA client), approval lifecycle, guarded `SMTPEmailProvider` |
| Sales Rep UI | `frontend/src/features/leads/`, `services/salesApi.ts`, `types/sales.ts` | Memory-only bearer token auth, lead list/search/detail, separate scores, full draft lifecycle |

---

## 2. Authentication & Claim Mapping

Provider-independent JWT verification via `PyJWT[crypto]` (`backend/app/core/auth.py`).

| Env Variable | Default | Purpose |
|---|---|---|
| `AUTH_JWT_ISSUER` | *(required)* | Exact trusted `iss` claim |
| `AUTH_JWT_AUDIENCE` | *(required)* | Exact expected `aud` claim |
| `AUTH_JWT_ALGORITHMS` | `RS256` | Comma-separated allowlist (`HS*` and `RS*/ES*` cannot be mixed; `none` rejected) |
| `AUTH_JWT_PUBLIC_KEY` | `""` | Static PEM public key (supports `\n` escapes) |
| `AUTH_JWT_JWKS_URL` | `""` | HTTPS-only JWKS endpoint with caching (`AUTH_JWKS_CACHE_TTL_SECONDS`) |
| `AUTH_JWT_HS256_SECRET` | `""` | Only when `HS*` is explicitly allowed; min 32 chars |
| `AUTH_CLAIM_SUB` | `sub` | User identity claim (dotted path supported) |
| `AUTH_CLAIM_WORKSPACE_ID` | `workspace_id` | Workspace claim (non-blank, ≤ 64 chars) |
| `AUTH_CLAIM_ROLES` | `roles` | List, whitespace/comma string, or nested path (e.g. `realm_access.roles`) |

- Missing/invalid/expired tokens → `401 Unauthorized` with `WWW-Authenticate: Bearer`.
- Missing server-side auth configuration → `503 Service Unavailable` (fail-closed).
- Browser model: **Bearer tokens kept in memory only** (no ambient cookies → no cookie CSRF exposure). Do not store JWTs in `localStorage`.

---

## 3. Versioned Sales HTTP Endpoints

| Method | Path | Allowed Roles | Notes |
|---|---|---|---|
| `GET` | `/health/live` | Public | Liveness probe |
| `GET` | `/health/ready` | Public | Checks `SELECT 1` (`503` on DB outage) |
| `GET` | `/api/v1/sales/me` | Any verified | Returns `actor_id`, `workspace_id`, `roles`, UI capability flags |
| `POST` | `/api/v1/sales/leads` | `sales_rep`, `admin`, `system` | Rate-limited; `201` created, `200` duplicate, `422` rejected |
| `GET` | `/api/v1/sales/leads` | `viewer`, `sales_rep`, `admin`, `system` | Paginated (`limit`/`offset`), `status`, `search` |
| `GET` | `/api/v1/sales/leads/{lead_id}` | `viewer`, `sales_rep`, `admin`, `system` | Separate completeness & qualification scores |
| `PATCH` | `/api/v1/sales/leads/{lead_id}` | `sales_rep`, `admin` | Editable fields only; blocks `workspace_id`, `lead_score`, etc. |
| `POST` | `/api/v1/sales/leads/{lead_id}/follow-up-drafts` | `sales_rep`, `admin`, `system` | Rate-limited; generates `draft` only (never auto-sends) |
| `GET` | `/api/v1/sales/leads/{lead_id}/follow-up-drafts` | `viewer`, `sales_rep`, `admin`, `system` | `404` if lead not in caller's workspace |
| `GET` | `/api/v1/sales/follow-up-drafts` | `viewer`, `sales_rep`, `admin`, `system` | Workspace-wide draft list |
| `GET` | `/api/v1/sales/follow-up-drafts/{draft_id}` | `viewer`, `sales_rep`, `admin`, `system` | Draft record |
| `GET` | `/api/v1/sales/follow-up-drafts/{draft_id}/delivery-status` | `viewer`, `sales_rep`, `admin`, `system` | Delivery state & `can_send` flag |
| `PATCH` | `/api/v1/sales/follow-up-drafts/{draft_id}` | `sales_rep`, `admin` | Edits `draft`/`pending_approval` (resets `pending_approval` → `draft`) |
| `POST` | `/api/v1/sales/follow-up-drafts/{draft_id}/submit` | `sales_rep`, `admin` | `draft` / `failed` → `pending_approval` |
| `POST` | `/api/v1/sales/follow-up-drafts/{draft_id}/approve` | `sales_rep`, `admin` | `pending_approval` → `approved` (requires valid `recipient_email`) |
| `POST` | `/api/v1/sales/follow-up-drafts/{draft_id}/reject` | `sales_rep`, `admin` | Moves to terminal `rejected` with sanitized reason |
| `POST` | `/api/v1/sales/follow-up-drafts/{draft_id}/cancel` | `sales_rep`, `admin` | Moves to terminal `cancelled` |
| `POST` | `/api/v1/sales/follow-up-drafts/{draft_id}/send` | `sales_rep`, `admin` | Rate-limited; `200` (`sent`/`already_sent`), `502` (`failed`), `503` (missing SMTP config) |

---

## 4. Scoring Definitions

- **Completeness (`lead_data_completeness_v1`):** syntactic presence across `contact_name` (10), `contact_email` (15), `contact_phone` (10), `company` (10), `interest` (20), `budget` (15), `timeline` (15), `source` (5).
- **Qualification (`lead_qualification_v1`):** explicit evidence-backed buying signals only across `interest` (25), `budget` (25), `timeline` (20), `contact_email` (10), `company` (10), `contact_phone` (5), `contact_name` (5). Missing, rejected, placeholder, vague (`ASAP`), zero/negated (`$0`, `no budget`), or unresolved (`TBD`) values score `0`.
- Neither score is a conversion probability, and neither automatically sets `LeadStatus.QUALIFIED`.

---

## 5. Migrations, PostgreSQL & Mailpit Staging

Alembic chain (SQLite batch-mode safe and PostgreSQL-compatible):
1. `20251216_0001` — `leads`.
2. `20251219_0002` — `leads.idempotency_key` + `uq_leads_workspace_idempotency` + `follow_up_drafts` (FK, status check, `sent`-requires-delivery-proof check, create/send idempotency uniques, workspace indexes).
3. `20251219_0003` — `audit_logs` (workspace-scoped sanitized append-only audit trail) + `rate_limit_buckets` (durable multi-process fixed-window counters).

Local staging services (`docker-compose.sales-staging.yml`, loopback-bound `127.0.0.1` only):
```bash
docker compose -f docker-compose.sales-staging.yml up -d
cd backend
DATABASE_URL=postgresql+psycopg://sales_dev:local_dev_only_change_me@127.0.0.1:5432/sales_staging \
  alembic -c alembic.ini upgrade head
```
Configure `SMTP_HOST=127.0.0.1`, `SMTP_PORT=1025`, `SMTP_FROM_EMAIL=sales@staging.local`, `SMTP_USE_TLS=false`, `SMTP_USE_SSL=false` for Mailpit (Web UI: `http://127.0.0.1:8025`).

**Production SMTP:** Inject `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_FROM_EMAIL`, `SMTP_USE_TLS=true` from your secret manager (AWS Secrets Manager, GCP Secret Manager, Vault, GitHub Environments). Never commit credentials.

---

## 6. Delivery Guarantee & Recovery Decision

We **retain the guarded synchronous sender** rather than introducing an unsafe in-process background queue (no Redis/broker worker runtime exists in this repo yet).

- **Guarantees:** Guarded synchronous send path with `send_idempotency_key`, DB check constraint `ck_follow_up_drafts_sent_has_delivery_proof` (prevents `SENT` without `provider_message_id` and `sent_at`), and `status="failed"` persisted on refusal/error. **Exactly-once delivery is NOT guaranteed.**
- **SMTP/database crash-window limitation:** SMTP cannot participate in a SQL transaction. An SMTP server may accept an email before the application successfully persists the `SENT` state. If the process crashes (or the database flush/commit fails) in that interval, the email may already have been delivered while the database does not show it as `SENT` (and `SalesPersistenceError` may be raised if the DB call fails while the process is still alive).
- **Operational implication:** Never blindly retry an ambiguous delivery. Operators must reconcile ambiguous delivery states against SMTP relay/provider logs (checking `Message-ID`, recipient, and timestamp) before retrying or resubmitting (`submit -> approve -> send`).

---

## 7. Running Tests

```bash
# Full backend test suite (SQLite + RS256 JWT + loopback SMTP sandbox)
backend/.venv/bin/python -m pytest -c backend/pytest.ini backend/tests -q

# Frontend checks
cd frontend && npm run lint && npm run typecheck && npm test && npm run build
```

For full architectural diagrams and operational procedures, see [docs/architecture/sales_agent_v2.md](../../../../docs/architecture/sales_agent_v2.md).
