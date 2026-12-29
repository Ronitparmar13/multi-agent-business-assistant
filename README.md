# Multi-Agent AI Business Assistant

**WeIntern Team 2** — Integrated Multi-Agent AI Business Assistant with shared contracts, **Main Router & LangGraph Orchestrator**, **Support RAG Agent**, **Sales Agent**, **Analytics Agent with Safe Code Execution**, Unified **Router & Chat** workspace, and an **Admin-Only Testing & QA Operations Console**.

> **Deployment status:** Code and automated tests are implemented for all four agents, the Unified Chat API, Admin QA diagnostics API, JWT auth, PostgreSQL/SQLite migrations, Mailpit/PostgreSQL local staging config, and the React frontend. **Production deployment still requires external identity provider (IdP) configuration, managed PostgreSQL credentials, and production SMTP credentials via a secret manager.** Do not deploy with local-dev compose defaults.

## Repository Layout

- `backend/app/core/` — `Settings`, constants, shared NVIDIA client (`llm.py`), JWT verifier (`auth.py`), DB-backed rate limiter & audit logger (`security.py`).
- `backend/app/database/` — SQLAlchemy `Base`, session factory, canonical ORM models (`Lead`, `FollowUpDraft`, `AuditLog`, `RateLimitBucket`), and workspace-scoped repositories.
- `backend/app/api/` — Versioned FastAPI routes (`/api/v1/chat/...`, `/api/v1/sales/...`, `/api/v1/analytics/...`, and admin-only `/api/v1/admin/qa/...`), strict Pydantic schemas, and auth/rate-limit dependencies.
- `backend/app/orchestrator/` — Main Router (`router.py`, prompt `1.1.0`), strict handoff-enforcing dispatcher (`dispatch.py`), and LangGraph orchestrator (`orchestrator.py`).
- `backend/app/main.py` — FastAPI app factory, health endpoints (`/health/live`, `/health/ready`), CORS, body-size cap (64 KiB JSON default; configured upload cap only on `POST /api/v1/analytics/datasets`), security headers, sanitized error handlers.
- `backend/app/agents/sales_agent/` — Extraction, deterministic validation, completeness & qualification scoring, auth boundary, workflow orchestration, follow-up drafts, and SMTP provider.
- `backend/app/agents/analytics_agent/` — CSV/XLSX ingestion, profiling, LLM structured planner, allowlisted pandas executor, Plotly-compatible chart builder, isolated sandbox worker, workspace cache, fixtures, service, and `run_agent`.
- `backend/app/tools/analytics/` — Reusable file/path validation, zip-bomb/XXE guards, formula-safe export, and allowlisted pandas operations.
- `backend/app/agents/support_agent/` — Support RAG agent with lazy ChromaDB initialization, read-only KB status checks, untrusted context delimiting, and canonical `adapter.py`.
- `backend/alembic/` — Schema migrations (`20251216_0001` → `20251219_0002` → `20251219_0003` → `20251219_0004` → `20251221_0005`).
- `frontend/` — Vite + React + TypeScript workspace with authenticated switcher for **Router & Chat**, **Sales Agent**, **Analytics Agent**, and admin-only **Testing & QA**.
- `scripts/` — Safe local launcher/shutdown (`start_dev.sh`, `stop_dev.sh`) and synthetic fixture generator (`generate_test_fixtures.py`).
- `docker-compose.sales-staging.yml` — Local PostgreSQL 16 + Mailpit SMTP sandbox stack (loopback-only).
- `docs/architecture/sales_agent_v2.md` — Sales Agent architecture and operational recovery docs.

## Quick Start (Local Staging)

1. **Copy environment placeholders** (never commit `.env`):
   ```bash
   cp .env.example .env
   ```
2. **Start PostgreSQL + Mailpit sandbox** (requires Docker):
   ```bash
   docker compose -f docker-compose.sales-staging.yml up -d
   ```
   Mailpit inbox UI: `http://127.0.0.1:8025` (SMTP on `127.0.0.1:1025`).
3. **Install backend dependencies & run migrations:**
   ```bash
   cd backend
   python3.12 -m pip install -r requirements.txt
   alembic -c alembic.ini upgrade head
   uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
   ```
4. **Configure JWT verification** (`AUTH_JWT_ISSUER`, `AUTH_JWT_AUDIENCE`, and `AUTH_JWT_PUBLIC_KEY` or HTTPS `AUTH_JWT_JWKS_URL`) before calling `/api/v1/sales/...`. The API fails closed with `503` if unconfigured and `401` on missing/invalid tokens.
5. **Run the Sales Rep frontend:**
   ```bash
   cd frontend
   npm install
   npm run dev
   ```

## Tests & Checks

```bash
# Backend full suite
backend/.venv/bin/python -m pytest -c backend/pytest.ini backend/tests -q

# Backend compile & diff checks
backend/.venv/bin/python -m compileall -q backend/app backend/evaluation backend/tests backend/alembic
git diff --check

# Frontend checks
cd frontend && npm run lint && npm run typecheck && npm test && npm run build
```

## Documentation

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
