# Multi-Agent AI Business Assistant

**WeIntern Team 2** — A full-stack, security-hardened **Multi-Agent AI Business Assistant** uniting a **Main Router & LangGraph Orchestrator**, **Support RAG Agent**, **Sales Agent**, and **Analytics Agent with Safe Code Execution** inside a single React + FastAPI + PostgreSQL platform.

![License: MIT](https://img.shields.io/badge/License-MIT-0f766e.svg)
![Python 3.12](https://img.shields.io/badge/Python-3.12-0e7490.svg)
![React 19 + TypeScript](https://img.shields.io/badge/React-19%20%2B%20TypeScript-1d4ed8.svg)
![FastAPI](https://img.shields.io/badge/FastAPI-Backend-047857.svg)
![Status: Deployed Live](https://img.shields.io/badge/Deploy-Live%20(Free%20Tier)-0f766e.svg)

## Live Demo

| Component | Platform | URL |
|---|---|---|
| **Web App (Frontend)** | Vercel Hobby | https://multi-agent-business-assistant-two.vercel.app |
| **API & Health Check** | Render Free (Docker, 512 MB) | https://maba-backend-nykj.onrender.com/health/ready |
| **Database** | Neon Serverless Postgres 18 | Managed (`aws-us-east-1`, Alembic head `20251230_0008`) |

> **Free-tier notes:**
> - The Render Free backend sleeps after ~15 minutes of inactivity; the first request after sleep can take **15–45 seconds** to wake up.
> - Container disk storage on Render Free is **ephemeral**: uploaded CSV/XLSX datasets and runtime-added PDFs reset on container restart/redeploy, while PostgreSQL records (users, leads, follow-up drafts, hand-offs, analytics metadata, persistent chat threads) and the **96 bundled NovaTech RAG chunks** remain intact.
> - Vercel rewrites `/api/*` and `/health/*` to Render so `HttpOnly` session cookies (`maba_session`) remain first-party.

---

## Architecture Overview

```text
User (React 19 + TypeScript + Vite)
  │
  ▼  First-party HttpOnly session cookie (email/password or Google OAuth PKCE) / JWT
FastAPI Backend (/api/v1/*)
  │
  ▼
Main Router Agent & LangGraph Orchestrator
  ├── Support RAG Agent  ──► Lite BM25 (512 MB cloud) or ChromaDB (local full) + Admin PDF KB
  ├── Sales Agent        ──► Lead extraction, dual scoring, human-approved follow-up emails
  ├── Analytics Agent    ──► CSV/XLSX profiling, typed JSON plan, allowlisted sandboxed pandas
  └── Conversational / Hand-off Queue ──► Write-only end-user → Admin inbox routing
  │
  ▼
PostgreSQL (Neon in prod / Docker Postgres in local staging) + SQLite local fallback
```

## Key Features & Team Ownership

| Component | Owner | Highlights |
|---|---|---|
| **Main Router & LangGraph Orchestrator** | Nayana | Structured intent routing, strict `handoff_required` enforcement, mixed-intent prompt-injection resistance, contextual conversational fallback (`general_chat.py`), persistent server-side chat sessions (`chat_threads`). |
| **Support RAG Agent** | Syed | Dual retrieval modes via `SUPPORT_RETRIEVAL_MODE`: **`lite`** (zero-PyTorch pure-Python Okapi BM25 reading all **96 bundled NovaTech chunks** from `chroma.sqlite3` + live Admin PDF uploads) for 512 MB cloud hosting, and **`chroma`** for full local embeddings. Source citations & untrusted-context delimiting. |
| **Sales Agent** | Kaushal | Lead extraction & deterministic validation, separate completeness and evidence-backed qualification scoring, callback/order intake concierge (`sales_concierge.py`, `sales_lead_capture.py`), human-approved follow-up email drafts, idempotent delivery via **Resend**, **Brevo**, or **SMTP** (Mailpit locally). |
| **Analytics Agent & Safe Code Execution** | Ronit | Validated CSV/XLSX ingestion (zip-bomb, XXE, path-traversal, and size/row/cell limits), multi-sheet profiling, natural-language-to-JSON planning (no arbitrary LLM Python execution), allowlisted deterministic pandas executor inside an isolated worker sandbox, interactive charts, formula-safe CSV exports, workspace cache, and transaction-consistent upload/delete flows. |

### Platform Capabilities

- **Authentication & Two-Tier RBAC**
  - Email/password sign-up & sign-in (`scrypt` password hashing, server-side DB sessions in `HttpOnly` cookies).
  - Optional **Google OAuth 2.0 / OIDC** (Authorization Code + PKCE S256, nonce validation).
  - Provider-independent JWT verification (fail-closed if unconfigured).
  - **Admin (`ADMIN`) vs. End User (`USER` / `viewer`):** Self-registered users start as least-privilege viewers with access to **Router & Chat** and their own persistent session history. Callbacks, purchase inquiries, and `Talk to human` requests route write-only into the Admin workspace inbox (`handoffs`, `sales/leads`) without exposing Admin data to viewers.
- **Unified Workspace UI**
  - **Router & Chat:** Live chat with inline CSV/XLSX/PDF attachment, `@mention` context deck (`MentionDeck`), streaming/thinking indicator (`LatticeLoader`), source citations (`SourceStack`), XSS-safe Markdown rendering (`SafeMarkdown`), and persistent sidebar chat sessions.
  - **Analytics Agent & Sales Agent Workspaces:** Sticky top `WorkspaceMenubar` splitting workflows into focused tabs:
    - Analytics: `Overview`, `Upload & Dataset Overview`, `Ask Your Dataset`, `Query History`
    - Sales: `Overview`, `Process Inquiry`, `Leads & Pipeline`, `Follow-Ups & Callbacks`
  - **Admin & QA Console:** Live Router playground, agent QA tabs, Hand-off Queue, and Admin PDF Knowledge Base manager.
  - **Interactive Visual System:** Custom zero-dependency `MagicBento` KPI/chart cards (real-data sparklines, bars, progress visuals, cursor spotlight), `BorderGlow`, and WebGL2 `Antigravity` particle field (honors `prefers-reduced-motion` and pauses when hidden) using a high-contrast Maritime Slate / Ocean Teal palette.

---

## Repository Layout

```text
.
├── backend/
│   ├── alembic/versions/            # 8 migrations: 20251216_0001 → 20251230_0008 (head)
│   ├── app/
│   │   ├── main.py                  # FastAPI factory, /health/live, /health/ready, CORS, body caps
│   │   ├── core/                    # config.py, llm.py (shared NVIDIA client), auth.py, oauth.py, security.py
│   │   ├── database/                # SQLAlchemy ORM models, session factory, workspace-scoped repositories
│   │   ├── orchestrator/            # router.py, dispatch.py, orchestrator.py, general_chat.py, sales_concierge.py, sales_lead_capture.py
│   │   ├── agents/
│   │   │   ├── support_agent/       # adapter.py, src/retriever.py, src/lite_retriever.py, bundled NovaTech KB
│   │   │   ├── sales_agent/         # extraction, scoring, qualification, drafts, email_provider.py (Resend/Brevo/SMTP)
│   │   │   └── analytics_agent/     # ingestion, profiling, planner, executor, chart_builder, sandbox, cache, service
│   │   ├── tools/analytics/         # File/path validation, zip-bomb/XXE guards, allowlisted pandas ops, safe export
│   │   └── api/routes/              # auth, chat, sales, analytics, handoffs, kb, admin_qa
│   ├── evaluation/                  # Evaluation suites & fixtures
│   ├── tests/                       # Unit, integration, E2E, and security tests
│   ├── Dockerfile                   # Full build (includes PyTorch / ChromaDB / sentence-transformers)
│   ├── Dockerfile.slim              # Slim 512 MB build (lite BM25 mode, no PyTorch)
│   ├── requirements.txt             # Full dependencies
│   ├── requirements-slim.txt        # Slim pinned dependencies for free cloud tiers
│   └── requirements.lock            # Locked full dependency set
├── frontend/
│   ├── src/
│   │   ├── App.tsx                  # Auth gate, persistent workspace shell, thread sync
│   │   ├── components/              # Antigravity, MagicBento, WorkspaceMenubar, BorderGlow, LatticeLoader, MentionDeck, SourceStack, SafeMarkdown
│   │   ├── features/                # chat/, leads/, analytics/, admin/
│   │   ├── services/                # Typed API clients (auth, chat, sales, analytics, adminQa, platform)
│   │   └── types/                   # Shared TypeScript contracts
│   ├── package.json                 # React 19, Vite 6, TypeScript 5, ESLint, Vitest
│   └── vercel.json                  # Same-origin /api and /health proxy rewrites to Render
├── docs/
│   ├── architecture/                # analytics_agent, oauth_and_platform, router_agent, sales_agent_v2, testing_qa_console
│   └── deployment/                  # FREE_HOSTING_GUIDE.md
├── scripts/                         # start_dev.sh, stop_dev.sh, generate_test_fixtures.py
├── docker-compose.yml               # Full local stack (Postgres 16 + Mailpit + backend + frontend)
├── docker-compose.sales-staging.yml # Local Postgres 16 + Mailpit SMTP sandbox only
├── render.yaml                      # Render Blueprint (Free Docker, virginia, Dockerfile.slim)
├── .env.example                     # Environment variable template (no real secrets)
├── .dockerignore                    # Slim build context exclusions (retains bundled KB)
└── LICENSE                          # MIT License
```

---

## Local Development Quick Start

### Prerequisites

- **Python 3.12**
- **Node.js 20+** and `npm`
- **Docker** (for local PostgreSQL 16 + Mailpit email sandbox)
- An **NVIDIA Integrate API key** (`NVIDIA_API_KEY`) for LLM calls

### 1. Configure Environment

```bash
cp .env.example .env
```

Fill in `NVIDIA_API_KEY` and any optional values (never commit `.env`).

### 2. Start PostgreSQL + Mailpit Sandbox

```bash
docker compose -f docker-compose.sales-staging.yml up -d
```

- **Mailpit UI:** `http://127.0.0.1:8025` (SMTP on `127.0.0.1:1025`)
- **PostgreSQL:** `postgresql+psycopg://sales_dev:local_dev_only_change_me@127.0.0.1:5432/sales_staging`

To run the full containerized stack instead:

```bash
docker compose up --build -d
```

### 3. Install Backend Dependencies, Migrate & Start API

```bash
cd backend
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt   # or requirements-slim.txt for lightweight local mode
alembic -c alembic.ini upgrade head
uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

Verify health:

```bash
curl http://127.0.0.1:8000/health/ready
# {"status":"ok","database":"ok"}
```

### 4. Start the Frontend

```bash
cd frontend
npm install
npm run dev
```

Open `http://localhost:5173`. Sign up with email/password immediately (or configure `GOOGLE_OAUTH_*` variables for Google Sign-In).

> **Note:** Self-registered accounts start as least-privilege `USER` (`viewer`). To promote your local account to `ADMIN`, run the SQL snippet in [Promote an Admin Account](#promote-an-admin-account) below against your database.

---

## Free Cloud Deployment (Vercel + Render + Neon)

The production deployment uses `backend/Dockerfile.slim` + `SUPPORT_RETRIEVAL_MODE=lite` so the entire platform runs comfortably inside **512 MB RAM** at zero cost. Full step-by-step details live in [docs/deployment/FREE_HOSTING_GUIDE.md](docs/deployment/FREE_HOSTING_GUIDE.md).

### 1. Database — Neon Postgres

1. Create a free Neon Postgres project in a region close to your backend (e.g., `aws-us-east-1` with Render `virginia`).
2. Copy the `postgresql://...sslmode=require` connection string. The backend automatically converts `postgres://` and `postgresql://` to `postgresql+psycopg://`.
3. `alembic upgrade head` runs automatically on container startup (current head: `20251230_0008`, 15 tables).

### 2. Backend — Render Free (Docker Blueprint)

Connect the repo in Render using **New → Blueprint** (auto-loads [`render.yaml`](render.yaml)) or create a Docker Web Service pointing to `backend/Dockerfile.slim` with build context `.`.

| Env Var | Required | Example / Notes |
|---|---|---|
| `DATABASE_URL` | Yes | Neon `postgresql://...sslmode=require` URL |
| `NVIDIA_API_KEY` | Yes | NVIDIA Integrate API key |
| `SUPPORT_RETRIEVAL_MODE` | Yes | `lite` (pure-Python BM25, keeps RAM < 512 MB) |
| `OAUTH_COOKIE_SECURE` | Yes | `true` |
| `OAUTH_COOKIE_SAMESITE` | Yes | `lax` (works with Vercel same-origin rewrite) |
| `ANALYTICS_SANDBOX_MODE` | Yes | `subprocess` |
| `ANALYTICS_MAX_MEMORY_MB` | Yes | `256` |
| `API_CORS_ORIGINS` | Yes | `https://<your-app>.vercel.app` |
| `OAUTH_FRONTEND_REDIRECT_URL` | Yes | `https://<your-app>.vercel.app/` |
| `GOOGLE_OAUTH_REDIRECT_URI` | Optional | `https://<your-app>.vercel.app/api/v1/auth/callback/google` |
| `GOOGLE_OAUTH_CLIENT_ID` / `GOOGLE_OAUTH_CLIENT_SECRET` | Optional | Enables Google OAuth sign-in |
| `OAUTH_ADMIN_EMAILS` | Optional | Comma-separated verified Google emails auto-granted admin |
| `OAUTH_ADMIN_DEFAULT_WORKSPACE_ID` | Yes | Target Admin inbox workspace ID (e.g. `ws-main-admin`) |
| `RESEND_API_KEY` | Recommended | HTTPS port-443 email via Resend (defaults sender to `onboarding@resend.dev`) |
| `BREVO_API_KEY` + `SMTP_FROM_EMAIL` | Alternative | HTTPS port-443 email via Brevo (`SMTP_FROM_EMAIL` must be a plain verified email) |

> **Important (Render Free outbound email):** Render Free blocks outbound SMTP ports **`25`, `465`, and `587`**. Use **`RESEND_API_KEY`** or **`BREVO_API_KEY`** (both send over HTTPS port `443` via `email_provider.py`). Provider selection order is `RESEND_API_KEY` → `BREVO_API_KEY` → `SMTP_*`.

### 3. Frontend — Vercel Hobby

1. Update [`frontend/vercel.json`](frontend/vercel.json) so `/api/:path*` and `/health/:path*` proxy to your Render backend URL.
2. Import the repository in Vercel with:
   - **Root Directory:** `frontend`
   - **Framework Preset:** `Vite`
   - **Environment Variables:** leave `VITE_API_BASE_URL` blank (uses same-origin rewrites), set `VITE_ENABLE_DEV_TOKEN_LOGIN=false`.

### Promote an Admin Account

After registering once on the live app, run this in the **Neon SQL Editor** (replacing the email placeholder):

```sql
INSERT INTO workspace_memberships (id, user_id, workspace_id, role)
SELECT gen_random_uuid()::text, u.id, wm.workspace_id, r.role
FROM users u
JOIN workspace_memberships wm ON wm.user_id = u.id
CROSS JOIN (VALUES ('admin'), ('owner'), ('sales_rep')) AS r(role)
WHERE u.email = 'your-admin-email@example.com'
ON CONFLICT DO NOTHING;
```

Sign out and sign back in to unlock **Sales Agent**, **Analytics Agent**, and **Admin & QA**.

---

## Database Migrations

Schema history in `backend/alembic/versions/`:

`20251216_0001` → `20251219_0002` → `20251219_0003` → `20251219_0004` → `20251221_0005` → `20251229_0006` → `20251229_0007` → `20251230_0008 (head)`

Core ORM models (`backend/app/database/models.py`): `User`, `Workspace`, `WorkspaceMembership`, `OAuthState`, `UserSession`, `ChatThreadRecord`, `Lead`, `FollowUpDraft`, `HandoffTicket`, `KnowledgeDocument`, `AnalyticsDataset`, `AnalyticsQuery`, `AuditLog`, and `RateLimitBucket`.

---

## Testing & Verification

```bash
# Backend full test suite
backend/.venv/bin/python -m pytest -c backend/pytest.ini backend/tests -q

# Focused checks
backend/.venv/bin/python -m pytest -c backend/pytest.ini \
  backend/tests/unit/test_support_lite_retriever.py \
  backend/tests/unit/test_https_email_providers.py \
  backend/tests/integration/test_oauth_handoffs_kb.py \
  backend/tests/unit/test_sales_concierge_and_greetings.py -q

# Bytecode compile & whitespace checks
backend/.venv/bin/python -m compileall -q backend/app backend/evaluation backend/tests backend/alembic
git diff --check

# Frontend lint, typecheck, unit tests & production build
cd frontend && npm run lint && npm run typecheck && npm test && npm run build
```

---

## Security Highlights

- **No arbitrary code execution:** Analytics LLM outputs a strictly validated Pydantic JSON plan executed via allowlisted pandas functions inside an isolated sandbox worker with CPU, memory, row, column, cell, and execution-time limits.
- **File & prompt-injection defense:** Zip-bomb/XXE guards, path-traversal protection, formula-safe CSV exports, untrusted-context delimiting in Support RAG, and mixed-intent isolation in the Main Router.
- **Fail-closed auth & tenant isolation:** Every workspace-scoped query enforces authenticated identity; `viewer` users cannot read Admin leads, datasets, or hand-offs; unconfigured JWT fails closed (`503`).
- **Transport & secret hygiene:** Request body-size caps (64 KiB JSON default; up to 512 KiB for persisted chat threads with embedded charts; upload cap restricted to dataset/PDF routes), CORS allowlist, DB-backed rate limiting, redacted error messages, and audit logging.

---

## Documentation

- [Free Cloud Hosting Guide (Neon + Render / Voroa + Vercel)](docs/deployment/FREE_HOSTING_GUIDE.md)
- [Local Development Guide](LOCAL_DEVELOPMENT.md)
- [Google OAuth & Finalized Platform Architecture](docs/architecture/oauth_and_platform.md)
- [Router Agent & Orchestration Architecture](docs/architecture/router_agent.md)
- [Unified Chat & Admin Testing / QA Console](docs/architecture/testing_qa_console.md)
- [Analytics Agent README](backend/app/agents/analytics_agent/README.md)
- [Analytics Agent Architecture & Sandbox Security](docs/architecture/analytics_agent.md)
- [Analytics Agent Evaluation Suite](backend/evaluation/analytics_agent/README.md)
- [Sales Agent README](backend/app/agents/sales_agent/README.md)
- [Sales Agent v2 Architecture & Recovery](docs/architecture/sales_agent_v2.md)
- [Project Architecture](PROJECT_ARCHITECTURE.md)
- [Team Development Rules](TEAM_DEVELOPMENT_RULES.md)

---

## License

This project is licensed under the [MIT License](LICENSE).
