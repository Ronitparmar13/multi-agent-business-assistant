# Google OAuth 2.0 / OIDC & Finalized Team 02 Platform Architecture

**Branch:** `feature/final-oauth-and-platform` (built on `feature/e2e-project-completion` / `6ba0753`, preserving `feature/router-hardening` / `7044abb`)
**Migration head:** `20251229_0006` (revises `20251221_0005`)

## 1. Google OAuth 2.0 / OIDC Flow (Authorization Code + PKCE)
All specialist authorization continues consuming `ActorContext` derived from `VerifiedPrincipal` — zero Sales, Analytics, Router, or Support permission code had to change.

```mermaid
flowchart LR
    UI["React Login (Sign in with Google)"] --> LOG["GET /api/v1/auth/login/google"]
    LOG --> DB1["oauth_states (hashed state, PKCE verifier, nonce)"]
    LOG --> G["Google Consent Screen (S256 PKCE)"]
    G --> CB["GET /api/v1/auth/callback/google"]
    CB --> EX["Token Exchange (httpx) + RS256 JWKS Verify"]
    EX --> PROV["Upsert users + personal workspace + memberships"]
    PROV --> SESS["user_sessions (SHA-256 hash) -> HttpOnly SameSite=Lax cookie"]
```

- **Personal workspace isolation:** Every first-time verified Google user automatically gets an isolated personal workspace (`ws-{user_id[:12]}`) with `owner` and `sales_rep` roles on **their own** workspace only.
- **Strict admin allowlist:** `admin` is granted **only** when `email_verified=true` AND `email.lower()` is in `OAUTH_ADMIN_EMAILS`. Admin users also receive membership in `OAUTH_ADMIN_DEFAULT_WORKSPACE_ID` (default `local-workspace`).
- **Dual auth compatibility:** `get_current_principal()` accepts either `Authorization: Bearer <JWT>` (preserving existing CI/API workflows) **or** the `maba_session` `HttpOnly` cookie, failing closed with `401` otherwise.
- **Developer Bearer JWT fallback:** Gated behind `VITE_ENABLE_DEV_TOKEN_LOGIN` (disabled in Docker production builds via `ARG VITE_ENABLE_DEV_TOKEN_LOGIN=false`).
- **Required Google Cloud Console setup:**
  - Create **OAuth 2.0 Client ID (Web application)**.
  - Add Authorized Redirect URI: `http://127.0.0.1:8000/api/v1/auth/callback/google` (plus your deployed HTTPS callback URL).
  - Set `GOOGLE_OAUTH_CLIENT_ID`, `GOOGLE_OAUTH_CLIENT_SECRET`, `OAUTH_ADMIN_EMAILS`, and (in HTTPS prod) `OAUTH_COOKIE_SECURE=true` in `.env` / secret manager.

## 2. Team 02 Spec Features Completed on This Branch
1. **Human Hand-off Queue (`/api/v1/handoffs`):** Automatically persists a `HandoffTicket` whenever `result.handoff_required=True` on `/api/v1/chat/messages` or `/api/v1/chat/stream`, plus manual **Talk to human** escalation button in Chat. Workspace-scoped management (`open` -> `in_review` -> `resolved` | `dismissed`) inside the Admin Console.
2. **Admin Knowledge Base Management (`/api/v1/admin/kb`):** Validates PDF magic bytes (`%PDF-`), rejects encrypted/empty PDFs, extracts pages via `pymupdf`, chunks (`800/150`), indexes into the shared lazy ChromaDB collection, tracks metadata in `knowledge_docs`, protects bundled NovaTech baseline PDFs, and deletes both chunks and stored PDFs for uploaded documents.
3. **SSE Streaming Chat (`POST /api/v1/chat/stream`):** Emits real `status` (`routing` -> `dispatching`), `agent_result` / `handoff`, `error`, and `done` events. Chat UI also adds inline CSV/XLSX dataset upload and XSS-safe Markdown rendering (`SafeMarkdown.tsx`, zero `dangerouslySetInnerHTML`).
4. **100-Query Labelled Router Evaluation (`evaluation/datasets/router_eval_v1.jsonl`):**
   - Live NVIDIA (`prompt_version=1.1.0`): **97.00% accuracy (97/100)**, **Handoff Precision 93.75%**, **Handoff Recall 100.00%**, `p50=1175 ms`, `p95=5295 ms`.
   - Per-agent F1: `support=0.980`, `sales=0.958`, `analytics=0.974`, `unknown=0.968`.
   - Full confusion matrix: `support 25/25`, `sales 23/25` (1 support, 1 unknown), `analytics 19/20` (1 unknown), `unknown 30/30`.
5. **Full-Stack Deployment Config:** Root `docker-compose.yml`, `backend/Dockerfile` (non-root user, runs `alembic upgrade head`), `frontend/Dockerfile` (multi-stage build with dev-token login disabled), and `frontend/nginx.conf` (SSE `proxy_buffering off`).

## 3. Coordination Note for Unmerged `origin/feature/router-agent`
Nayana's unmerged `origin/feature/router-agent` (`d175b70`) contains shared conversation memory migrations and lazy ChromaDB loading. When merging both branches into `develop`:
1. Run `alembic merge heads` (or rebase `20251229_0006` onto the memory migration head).
2. Reconcile `retriever.py` keeping `upsert_document_chunks`, `delete_document_chunks`, and `get_knowledge_base_status`.
3. Reconcile `chat.py` keeping `_persist_post_run` (handoff tickets + Analytics commit) and SSE streaming alongside Nayana's memory persistence hooks.
