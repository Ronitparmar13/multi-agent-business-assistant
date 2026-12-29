# Project Architecture

**Project:** Multi-Agent AI Business Assistant
**Team:** Weintern Team 2
**Branch documented:** `feature/sales-agent` / `develop` at the Milestone 0 foundation
**Rule:** this document describes the repository as it exists. Planned work is labelled **Planned**, not present.

If a file, schema, or service is not listed as implemented, it does not exist yet. Do not invent parallel copies of shared contracts.

---

## 1. Repository layout (implemented)

```text
TEAM_DEVELOPMENT_RULES.md          # team engineering contract
PROJECT_ARCHITECTURE.md            # this file
.env.example                       # environment variable names only
backend/
  requirements.txt                 # installation entry point (-r requirements.lock)
  requirements.in                  # direct dependencies (source for lockfile)
  requirements.lock                # reproducible lockfile (uv)
  alembic.ini                      # Alembic config
  alembic/                         # migrations
  pytest.ini
  app/
    core/                          # settings, constants, shared NVIDIA client
    schemas/                       # AgentRequest, AgentResult, Citation, RoutingDecision
    database/                      # SQLAlchemy Base, session, Lead, lead_repository
    orchestrator/state.py          # shared LangGraph AgentState
    agents/support_agent/          # Kayden Support RAG (only specialist implemented)
    api/routes/                    # empty scaffold
    guardrails/                    # empty scaffold
    models/                        # empty scaffold (do not put SQLAlchemy models here)
    services/                      # empty scaffold
    tools/analytics/               # empty scaffold
    utils/                         # empty scaffold
    main.py                        # empty FastAPI entry (not wired)
  tests/unit/                      # foundation tests
frontend/                          # empty React scaffold only
storage/chroma/                    # reserved path; Support RAG does not use it yet
evaluation/                        # reserved; Support eval lives with the agent
```

SQLAlchemy models live in `backend/app/database/models.py`, not `backend/app/models/`.

---

## 2. Runtime architecture (as of Milestone 0)

There is **no** running FastAPI orchestrator yet. `backend/app/main.py` is empty.

The only executable specialist is the Support RAG agent. It is a standalone LangGraph script package:

```text
START → classify → retrieve → generate → END
                 ↘ handoff → END
```

- **Public CLI entry:** `backend/app/agents/support_agent/src/test_agent.py`
  `def run_agent(query)` — synchronous, prints results. Not the shared `async def run_agent(request: AgentRequest) -> AgentResult`.
- **Compiled graph:** `support_graph` in `graph.py`.
- **Local state:** `SupportState` in `support_agent/src/state.py` (unchanged).
- **Local intent router:** `classify_query` in `support_agent/src/routing.py` (not the shared `route_request`).
- **Local LLM client:** `support_agent/src/llm.py` (not yet switched to `app.core.llm`).

Shared foundation modules added in Milestone 0 are **importable contracts**. Specialists must import them. They are not wired into Support RAG yet (see §7).

---

## 3. Support RAG — actual interfaces

### 3.1 `SupportState` (`agents/support_agent/src/state.py`)

| Field | Type | Role |
|---|---|---|
| `query` | `str` | User utterance |
| `intent` | `support \| sales \| analytics \| unknown` | Classifier output |
| `route` | `retrieve \| handoff \| fallback` | Graph branch (`fallback` is only the invoke seed) |
| `context` | `str` | Concatenated retrieved passages |
| `sources` | `list` | `{source, page}` dicts |
| `answer` | `str` | Customer-facing text |
| `retry_count` | `int` | Present; unused by current nodes |
| `handoff_to` | `str` | Set to `"main_router"` on non-support |
| `handoff_reason` | `str` | Copy of `intent` |

### 3.2 LLM (`agents/support_agent/src/llm.py`)

| Setting | Value |
|---|---|
| Client | `openai.OpenAI` |
| `base_url` | `https://integrate.api.nvidia.com/v1` |
| Env key | `NVIDIA_API_KEY` |
| Model | `nvidia/nemotron-3.5-lightning-30b-a3b` |
| `temperature` | `0.2` |
| `max_tokens` | `1500` |
| `timeout` | `120.0` |
| `max_retries` | `2` |
| Extra | `chat_template_kwargs.enable_thinking = False` |
| Return type | `langchain_core.messages.AIMessage` |

Public function: `generate_response(messages) -> AIMessage`.

### 3.3 Retrieval

- Collection: `novatech_support`
- Persist path: `backend/app/agents/support_agent/chroma_db/` (gitignored)
- Embedding: `sentence-transformers/all-MiniLM-L6-v2`
- Chunking: `RecursiveCharacterTextSplitter(chunk_size=800, chunk_overlap=150)`
- Query: `retrieve_documents(query, top_k=5) -> list[dict]` with `content`, `source`, `page`, `distance`
- Corpus: six NovaTech PDFs under `support_agent/Data/`

### 3.4 Graph nodes

| Node | Reads | Writes |
|---|---|---|
| `classify_query` | `query` | `intent`, `route` |
| `retrieve_node` | `query` | `context`, `sources` |
| `generate_node` | `query`, `context` | `answer` |
| `handoff_node` | `intent` | `answer=""`, `handoff_to`, `handoff_reason` |

Classifier JSON: `{"intent": "<category>"}`. Route is `retrieve` iff `intent == "support"`, else `handoff`.

### 3.5 Evaluation

- Dataset: `src/evaluation/datasets/support_eval_dataset.json` (50 cases; inputs use `question`, not `query`)
- Runners: `eval.py` and `eval_all_rag_metrics_fixed.py` (LangSmith)
- Metrics: routing accuracy, source accuracy, LLM-as-judge quality

---

## 4. Shared contracts (Milestone 0)

Canonical Pydantic models — import these; do not redefine them in agent folders:

| Symbol | Module |
|---|---|
| `Citation`, `AgentRequest`, `AgentResult` | `app.schemas.agent` |
| `RoutingDecision` | `app.schemas.routing` |
| `AgentState` | `app.orchestrator.state` |
| `Settings` / `get_settings` | `app.core.config` |
| Shared NVIDIA `generate_response` | `app.core.llm` |
| `Lead`, `LeadStatus`, `Base` | `app.database.models` |
| `get_db`, `get_engine` | `app.database.session` |
| `create_lead`, `get_lead`, `list_leads`, `update_lead` | `app.database.lead_repository` |

Canonical identifiers: `user_id`, `workspace_id`, `conversation_id`, `message_id`, `query`, `selected_agent`, `confidence`, `agent_result`, `dataset_id`, `handoff_required`.

Recommended specialist signature (not used by Support yet):

```python
async def run_agent(request: AgentRequest) -> AgentResult: ...
```

Recommended router signature (not implemented):

```python
async def route_request(request: AgentRequest) -> RoutingDecision: ...
```

---

## 5. Database (Milestone 0)

- Engine URL: `DATABASE_URL` (default `sqlite:///./backend_app.db` for local/tests).
- One `leads` table (`Lead`). Sales must reuse this model. Do not add a second Lead class under `sales_agent`.
- Schema changes go through Alembic (`backend/alembic`).
- `Lead.status` defaults to `new` in both ORM and database, and a `CHECK` constraint (`ck_leads_status_valid`) allows only the `LeadStatus` values.
- `Lead.scoring_breakdown` uses `MutableDict` so in-place dict changes are saved.
- **Repository scope:** Workspace-scoped Lead create, read, list and update operations. There is no delete operation in this milestone.
- **Workspace isolation:** every read and write on an existing lead must go through `backend/app/database/lead_repository.py`. Every function requires a non-empty `workspace_id` with at most 64 characters and filters by it. The SQL `UPDATE` statement for `update_lead` includes both `id` and `workspace_id` conditions, so a cross-workspace update changes nothing and returns `None`. Cross-workspace reads return `None`. The repository never commits; the caller owns the transaction.
- **Authentication boundary:** the repository layer is not authentication. Authentication does not yet exist, and workspace membership authorization does not yet exist. The repository does not verify who the caller is and does not check workspace membership. Future API routes must derive `workspace_id` from an authenticated and authorised principal. Client-supplied workspace IDs must not be trusted, including `AgentRequest.workspace_id`. Until that API authorization layer exists, the project is **not** fully multi-tenant secure.

---

## 6. Configuration

Environment variables (see `.env.example`) take priority over the `.env` file. The shared `Settings` class always loads `<repo>/.env`, so commands behave the same from the repository root or from `backend/`. Support RAG has its own loader and is unchanged.

Variables:

| Variable | Purpose |
|---|---|
| `NVIDIA_API_KEY` | NVIDIA integrate API (required only when calling the LLM) |
| `NVIDIA_BASE_URL` | OpenAI-compatible NVIDIA endpoint |
| `NVIDIA_MODEL` | Chat model id |
| `NVIDIA_TEMPERATURE` | Sampling temperature |
| `NVIDIA_MAX_TOKENS` | Completion cap |
| `NVIDIA_TIMEOUT` | Client timeout seconds |
| `NVIDIA_MAX_RETRIES` | Client retries |
| `DATABASE_URL` | SQLAlchemy URL |
| `LANGSMITH_API_KEY` | Optional; Support eval only |

Never commit `.env` or real keys.

---

## 7. Support RAG migration plan (do not execute in Milestone 0)

Kayden's Support files stay intact. A later coordinated PR may:

1. Change `support_agent/src/llm.py` to re-export `generate_response` from `app.core.llm` (same name, same return type, same error types) **or** replace `from llm import generate_response` with `from app.core.llm import generate_response`.
2. Keep `SupportState` until the orchestrator invokes Support through `AgentState`. Mapping:
   - `query` → `query`
   - `intent` / `selected_agent` → align on `selected_agent` + optional `intent`
   - `sources` → `Citation` list on `AgentResult.citations`
   - `handoff_to` / `handoff_reason` / empty `answer` → `AgentResult.handoff_required`
3. Replace CLI `run_agent(query)` with a wrapper that builds `AgentRequest` — **do not silently rename the existing function** in the same PR as behaviour changes.
4. Move Chroma persist path to `storage/chroma/` only with an ingestion re-run and eval check.
5. Shrink or remove `classify_query` once `route_request` exists, so Support does not own sales/analytics routing.

Until that PR, two LLM modules exist on purpose: Support's working copy and `app.core.llm` as the future single client. New agents must import `app.core.llm` only.

---

## 8. Known integration gaps

1. `TEAM_DEVELOPMENT_RULES.md` lived only on `feature/shared-foundation` until Milestone 0 copied it onto the integration branch.
2. No FastAPI routes, WebSocket events, or frontend API types.
3. No orchestrator graph; Support `handoff_to = "main_router"` has no consumer.
4. No Sales or Analytics agent implementations.
5. Support `run_agent(query)` is not `AgentRequest` / `AgentResult`.
6. Support still classifies `sales` / `analytics` / `unknown` locally.
7. `backend/app/models/` vs `backend/app/database/` — use `database/` for ORM.
8. `storage/chroma/` is unused; Support writes `support_agent/chroma_db/`.
9. `backend/requirements.txt` now includes `requirements.lock`; Support deps are declared there. Not yet installed or test-run on this machine.
10. Eval loaders look for `.env` under `support_agent/src/`, while `llm.py` uses process `load_dotenv()`.
11. No authentication, user model or workspace membership model exists. API authorization must be added before multi-tenant use.
12. No API routes use `lead_repository` yet; it is ready for future routes and services.

---

## 9. Frontend

Scaffold only (`frontend/src/features/leads/` is empty). When APIs exist, generate or share types from the FastAPI schema. Do not invent a second `AgentResult` in React.

---

## 10. How to run (current)

Support RAG (from `backend/app/agents/support_agent/src`, after local ingest and `NVIDIA_API_KEY`):

```bash
python ingestion.py
python test_agent.py
```

Install backend dependencies (Python 3.12). One entry point: `requirements.txt` includes `requirements.lock`.

```bash
cd backend
python3.12 -m pip install -r requirements.txt
```

Foundation tests (from `backend/`):

```bash
python3.12 -m pytest
```

---

## 11. Addendum — Analytics Agent & Safe Code Execution (`feature/analytics-agent`)

The sections above reflect the original Milestone 0 snapshot. Since then, Sales Agent (`PR #1–#3`) and Analytics Agent (`feature/analytics-agent`) have been implemented on top of the shared foundation:

- **FastAPI app (`backend/app/main.py`):** live with `/health/live`, `/health/ready`, `/api/v1/sales/...`, and `/api/v1/analytics/...`.
- **Canonical ORM & migrations (`backend/app/database/models.py`, `backend/alembic/`):** `leads`, `follow_up_drafts`, `audit_logs`, `rate_limit_buckets`, `analytics_datasets`, `analytics_queries` (`20251216_0001` → `20251221_0005`).
- **Analytics Agent (`backend/app/agents/analytics_agent/`, `backend/app/tools/analytics/`):** CSV/XLSX ingestion with zip-bomb/XXE guards, deterministic profiling, shared NVIDIA LLM structured planner (`AnalysisPlan`), allowlisted pandas execution inside an isolated `python -I` subprocess sandbox (plus optional hardened Docker runner), Plotly-compatible chart specs, workspace-scoped cache, formula-safe CSV export, and canonical `async def run_agent(request: AgentRequest) -> AgentResult`.
- **Frontend (`frontend/src/`):** authenticated React/Vite/TypeScript shell switching between **Sales Agent** (`features/leads/`) and **Analytics Agent** (`features/analytics/`), sharing memory-only Bearer JWT auth.
- **Detailed docs:** see [docs/architecture/analytics_agent.md](docs/architecture/analytics_agent.md) and [backend/app/agents/analytics_agent/README.md](backend/app/agents/analytics_agent/README.md).
- **Still Planned (overall platform):** unified main Router (`route_request`), Support RAG wrapper on `AgentRequest`/`AgentResult`, conversation memory subsystem, streaming chat UI, and human-handoff queue UI.

---

## 12. Addendum — Main Router & Unified Chat API (`feature/router-hardening`)

The main Router (`PR #5` / `84389d2`) and its hardening pass (`feature/router-hardening`) are now implemented:

- **Unified Chat API (`backend/app/api/routes/chat.py`):** `POST /api/v1/chat/messages` derives `user_id` and `workspace_id` strictly from JWT verification (`get_current_actor`), forbids extra spoofed fields, runs `run_orchestrator()`, and commits open Analytics transactions so flushed query history persists.
- **Router & Orchestrator (`backend/app/orchestrator/`):** `route_request()` (prompt `1.1.0`) classifies into `support`, `sales`, `analytics`, or `unknown` with XML delimiter isolation, mixed-intent prompt-injection rules, strict JSON/type validation, and async offloading via `asyncio.to_thread()`.
- **Dispatch & Confidence Contract (`backend/app/orchestrator/dispatch.py`):** allowlisted dispatch enforces `decision.handoff_required` before executing any specialist, checks trusted `actor_id` and `workspace_id` for Analytics, keeps `AgentResult.confidence` as the specialist's own reported confidence (`0.0` when unreported), and preserves the original `RoutingDecision` (including routing confidence) under `metadata["routing"]`.
- **Support RAG wrapper:** `backend/app/agents/support_agent/adapter.py` adapts the Support nodes to `async def run_agent(request: AgentRequest) -> AgentResult`.
- **Detailed docs:** see [docs/architecture/router_agent.md](docs/architecture/router_agent.md).
- **Still Planned (overall platform):** dedicated chat rate-limit setting, conversation memory subsystem, streaming chat UI, and persistent human-handoff queue UI.

---

## 13. Addendum — Unified Chat & Admin Testing / QA Platform (`feature/e2e-project-completion`)

Built directly on top of `feature/router-hardening` (`7044abb`):

- **Durable Chat rate limiting (`backend/app/core/config.py`, `backend/app/api/routes/chat.py`):** `POST /api/v1/chat/messages` now enforces `rate_limit_chat_per_window` (default `60`) using the existing `rate_limit_buckets` table (no schema migration required).
- **Support RAG resilience (`backend/app/agents/support_agent/src/retriever.py`, `nodes.py`):** Lazy ChromaDB/embedding initialization prevents import-time stalls and missing-index crashes; adds read-only `get_knowledge_base_status()` (reports `6` PDFs and `96` indexed chunks without loading PyTorch); wraps retrieved context in `<UNTRUSTED_SUPPORT_DOCS>` and skips LLM calls when retrieval is empty.
- **Admin-only QA Diagnostics API (`backend/app/api/routes/admin_qa.py`, `backend/app/api/schemas/admin_qa.py`):** Every endpoint enforces verified JWT + `admin` role (`HTTP 403` otherwise): `/principal`, `/status`, `/security-checks`, `/sales/extract-preview`, and `/synthetic-datasets` (backed by canonical `backend/app/agents/analytics_agent/fixtures.py`).
- **Frontend (`frontend/src/App.tsx`, `features/chat/`, `features/admin/`):** Added **Router & Chat** workspace (session-only transcript, dataset selector, confidence breakdown, citations, metadata) and admin-only **Testing & QA** console (Overview, Router 15-scenario playground, Support, Sales non-destructive preview + explicit confirm dialog, Analytics synthetic fixture runner + session-scoped cleanup, Security regression + live `401` probes, E2E smoke suite, Execution History with JWT-redacted JSON/formula-safe CSV export).
- **Local dev & fixtures (`scripts/`, `evaluation/fixtures/analytics/`, `LOCAL_DEVELOPMENT.md`):** Safe macOS/Linux `start_dev.sh` and `stop_dev.sh` plus deterministic `generate_test_fixtures.py`.
- **Detailed docs:** see [docs/architecture/testing_qa_console.md](docs/architecture/testing_qa_console.md) and [LOCAL_DEVELOPMENT.md](LOCAL_DEVELOPMENT.md).
- **Still Planned (overall platform):** persistent cross-session conversation memory, streaming chat responses, persistent human-handoff queue UI, and Playwright browser automation package.

---

## 14. Addendum — Google OAuth, Handoff Queue, KB Manager, SSE & 100-Q Eval (`feature/final-oauth-and-platform`)

Built on `feature/e2e-project-completion` (`6ba0753`, migration `20251229_0006`):

- **Google OAuth 2.0 / OIDC (`backend/app/core/oauth.py`, `backend/app/api/routes/auth.py`):** Authorization Code + PKCE (`S256`), single-use DB-backed CSRF `state`, OIDC `nonce`, Google RS256 JWKS ID-token verification, `email_verified=true` enforcement, personal workspace creation (`owner`, `sales_rep`), strict `OAUTH_ADMIN_EMAILS` admin allowlist, `HttpOnly` `SameSite=Lax` DB-backed sessions (`user_sessions`), workspace switching, and revocation on logout. Existing Bearer JWT verification remains supported for tests/CI.
- **Human Hand-off Queue (`backend/app/api/routes/handoffs.py`, `HandoffQueueTab.tsx`):** Automatic `HandoffTicket` persistence on `handoff_required=True` + manual Chat **Talk to human** escalation + workspace-scoped `open`/`in_review`/`resolved`/`dismissed` management.
- **Admin Knowledge Base Manager (`backend/app/services/kb_service.py`, `backend/app/api/routes/kb.py`, `KnowledgeBaseTab.tsx`):** PDF upload validation (`%PDF-`), `pymupdf` extraction, ChromaDB chunking/indexing, deletion of uploaded docs, bundled baseline protection.
- **SSE Streaming Chat (`POST /api/v1/chat/stream`), Inline CSV/XLSX Upload & Safe Markdown (`SafeMarkdown.tsx`).**
- **100-Query Router Eval (`evaluation/datasets/router_eval_v1.jsonl`, `backend/evaluation/router_agent/eval_router.py`):** Live NVIDIA prompt `1.1.0` achieved **97.00% accuracy (97/100)**, **93.75% handoff precision**, **100.00% handoff recall**, `p50=1175 ms`, `p95=5295 ms`.
- **Full-Stack Deployment (`docker-compose.yml`, `backend/Dockerfile`, `frontend/Dockerfile`, `frontend/nginx.conf`).**
- **Detailed docs:** see [docs/architecture/oauth_and_platform.md](docs/architecture/oauth_and_platform.md).
