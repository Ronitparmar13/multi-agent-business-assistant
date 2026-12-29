# Unified Chat & Admin Testing / QA Console

**Branch:** `feature/e2e-project-completion` (built on top of `feature/router-hardening` / `7044abb`)

## 1. Unified Router & Chat Workspace (`frontend/src/features/chat/`)
- Connects directly to `POST /api/v1/chat/messages` using the in-memory Bearer JWT.
- Supports optional Analytics `dataset_id` context from workspace datasets.
- Clearly differentiates **router confidence** (`metadata.routing.confidence`) from **specialist confidence** (`result.confidence`).
- Displays specialist badge (`support`, `sales`, `analytics`, `unknown`), handoff target/reason, request ID, latency (`ms`), expandable citations, and expandable structured metadata JSON.
- Explicitly notes that transcript history is **session-only** (persistent cross-session conversation memory is a future milestone).

## 2. Admin-Only Testing & QA Backend API (`backend/app/api/routes/admin_qa.py`)
Every route requires a verified JWT **and** the `admin` role (`HTTP 403` otherwise):
- `GET /api/v1/admin/qa/principal` — verified actor, workspace, roles, issuer, audience, token expiry, and derived capabilities (zero secrets).
- `GET /api/v1/admin/qa/status?probe_llm=false` — live component checks across Backend API, Database + Alembic revision, JWT config, Main Router, Support RAG Knowledge Base (read-only SQLite count on `chroma_db/chroma.sqlite3` without loading PyTorch), Sales Agent, Analytics & Sandbox, LLM Provider (`not_tested` unless `probe_llm=true`), and SMTP/Mailpit (loopback detection; never sends email).
- `POST /api/v1/admin/qa/security-checks` — non-destructive in-memory suite (serialized with `asyncio.Lock`) verifying `alg=none` rejection, expired JWT rejection, missing `workspace_id` claim rejection, `ChatMessageRequest` spoofing rejection, Analytics cross-workspace & viewer upload denial, Sales non-approver denial, `dispatch_agent` handoff enforcement, and natural-language `dataset_id=` spoof ignoring.
- `POST /api/v1/admin/qa/sales/extract-preview` — runs real Sales extraction plus separate completeness and qualification scoring with **zero DB writes**.
- `GET /api/v1/admin/qa/synthetic-datasets` — serves the 4 deterministic synthetic CSV fixtures from `backend/app/agents/analytics_agent/fixtures.py`.

## 3. Admin-Only Testing & QA Frontend Console (`frontend/src/features/admin/`)
Visible only when `principal.roles` includes `admin` (with backend `403` remaining authoritative):
- **Overview** — real-time health cards, latest run KPI counts (`PASS` / `FAIL` / `SKIPPED` / `ERROR` — skipped is never counted as passed), `Run all safe tests`, `Refresh health`, `Probe live LLM`.
- **Router** — custom playground + 15 predefined scenarios against `POST /api/v1/chat/messages` (scenario #15 verifies `handoff_required=True` enforcement via `/api/v1/admin/qa/security-checks`).
- **Support** — 8 predefined NovaTech questions + custom question through unified Router, showing selected agent, answer, document names, page numbers, chunks, and excerpts.
- **Sales** — 3 fictional sample conversations (`Priya Shah`, `Rahul Mehta`, `Ananya Patel`) running non-destructive preview by default; explicit `<dialog>` confirmation required before persisting a test lead (`source="admin_qa_test"`).
- **Analytics** — downloads or uploads synthetic CSV fixtures (explicit `<dialog>` confirmation), profiles, runs 10 QA scenarios (including invalid column, unsupported request, and unsafe code rejection), reuses `AnalyticsResultsPanel` & `AnalyticsChart`, exports formula-safe CSV, and deletes **only** session-created synthetic datasets.
- **Security** — principal/capability card + live browser `401` unauthenticated/invalid-JWT probes + backend security regression suite.
- **E2E Tests** — cross-agent non-destructive smoke runner (`Health -> 401 -> Security -> Greeting -> Support RAG -> Sales Preview`).
- **Execution History** — session history with Copy JSON, Download JSON, and Download formula-safe CSV (all JWT-like strings redacted as `[REDACTED_JWT]`).

## 4. Security & Privacy Guarantees
- Zero API keys, JWT signing secrets, `DATABASE_URL`, or `SMTP_PASSWORD` values returned by any endpoint.
- No token-minting HTTP endpoint exists.
- Reports redact JWT-like strings and neutralize spreadsheet formula prefixes (`=`, `+`, `-`, `@`, `\t`, `\r`).
- Durable rate limiting added to `POST /api/v1/chat/messages` (`rate_limit_chat_per_window=60`).
