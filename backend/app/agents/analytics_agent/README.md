# Analytics Agent & Safe Code Execution

Production-conscious **Analytics Agent** specialist for **WeIntern Team 2 — Multi-Agent AI Business Assistant**.

> **Status:** CSV/XLSX ingestion, validation, deterministic profiling, LLM-planned structured operations, allowlisted pandas execution, isolated subprocess sandbox (plus optional hardened Docker runner), Plotly-compatible chart specs, Alembic migration (`20251221_0005`), authenticated `/api/v1/analytics` API, React Analytics Workspace, security red-team tests, evaluation suite, and synthetic 10-step demo are implemented and verified locally. Live NVIDIA planning requires `NVIDIA_API_KEY` at runtime.

---

## Architecture & Modules

| Module | Responsibility |
|---|---|
| `schemas.py` | Strict `extra="forbid"` Pydantic models (`AnalysisPlan`, `DatasetProfile`, `ChartSpec`, `AnalyticsQueryResponse`, `SandboxRequest`/`Result`). |
| `auth.py` | Least-privilege analytics RBAC reusing canonical `ActorContext` (`analytics_read`, `upload`, `query`, `delete`). |
| `ingestion.py` | Safe CSV (`utf-8-sig`, `utf-8`, `cp1252`) and XLSX (non-macro OOXML, zip-bomb/XXE checked, multi-sheet selection) parsing + opaque server-side workspace storage. |
| `profiling.py` | Conservative type inference (`numeric`, `datetime`, `boolean`, `categorical`, `text`, `empty`), missing/duplicate stats, bounded preview, sanitized LLM schema. |
| `prompts.py` | Versioned planner prompt (`analytics_planner_v1`) with strict untrusted-data delimiters. |
| `planner.py` | Shared NVIDIA client (`app.core.llm.generate_response`) producing validated `AnalysisPlan` JSON, pre-/post-LLM safety checks, schema validation, narrow deterministic fallback for summary/missing-values. |
| `executor.py` | Deterministic interpreter converting validated `AnalysisPlan` into allowlisted pandas ops, factual summaries, KPIs, and paginated tables. |
| `chart_builder.py` | Strictly typed Plotly-compatible `ChartSpec` (`bar`, `line`, `pie`, `histogram`, `scatter`) from computed results only. |
| `_sandbox_worker.py` / `sandbox.py` | Isolated `python -I` subprocess worker (secret-free env, `RLIMIT_CPU`/`RLIMIT_FSIZE`/`RLIMIT_AS` on Linux, `sys.addaudithook`, wall-clock kill, output cap) and optional hardened Docker runner. |
| `cache.py` | Thread-safe workspace/dataset/SHA-256/sheet/plan-scoped LRU/TTL cache. |
| `service.py` | Coordinates auth, ingestion, sandbox execution, caching, DB history persistence, and formula-safe CSV export. |
| `agent.py` | Canonical specialist entry point `async def run_agent(request: AgentRequest) -> AgentResult`. |
| `evaluation.py` | Facade exporting `backend/evaluation/analytics_agent/` runner and report helpers. |

Reusable allowlisted primitives live in `backend/app/tools/analytics/` (`validation.py`, `operations.py`).

## Role Permissions

| Role | Read/Profile/Preview/History/Export | Upload | Query | Delete |
|---|---:|---:|---:|---:|
| `viewer` | Yes | No | No | No |
| `system` | Yes | No | Yes | No |
| `analyst` | Yes | Yes | Yes | No |
| `admin`, `owner`, `business_owner` | Yes | Yes | Yes | Yes |
| `sales_rep` (alone) | No | No | No | No |

## HTTP Endpoints (`/api/v1/analytics`)

- `GET /me` — Caller identity & capability flags
- `POST /datasets` — Multipart CSV/XLSX upload (optional `sheet_name`), rate-limited
- `GET /datasets` — Paginated workspace dataset list (`search`, `limit`, `offset`)
- `GET /datasets/{dataset_id}` — Metadata, profile, optional bounded preview
- `GET /datasets/{dataset_id}/preview` — Paginated preview rows
- `GET /datasets/{dataset_id}/profile` — Full deterministic dataset profile (optional `sheet_name`)
- `GET /datasets/{dataset_id}/sheets` — Available worksheets for XLSX
- `DELETE /datasets/{dataset_id}` — Soft-delete metadata, remove file, invalidate cache
- `POST /datasets/{dataset_id}/queries` — Natural-language analytics query, rate-limited
- `GET /datasets/{dataset_id}/queries` — Paginated query history
- `GET /datasets/{dataset_id}/queries/{query_id}` — Query detail with bounded result & plan
- `GET /datasets/{dataset_id}/queries/{query_id}/export` — Formula-injection-sanitized CSV download

## Future Router / Orchestrator Integration

`backend/app/agents/analytics_agent/agent.py` exports:

```python
async def run_agent(
    request: AgentRequest,
    *,
    db: Session | None = None,
    actor: ActorContext | None = None,
    llm_fn: AnalyticsLLMFn | None = None,
) -> AgentResult
```

When the main Router classifies a turn as `selected_agent="analytics"`, it should:
1. Build `ActorContext(..., trusted=True)` from the verified JWT principal (never trust `request.workspace_id` alone).
2. Pass `dataset_id` (and optional `sheet_name`) inside `request.metadata`.
3. Inspect `result.handoff_required` (`main_router` target) for unsafe or low-confidence requests.
4. Stream `result.answer` and structured `result.metadata["result"]` (KPIs, table, Plotly-compatible chart spec) through the shared chat interface.

## Local Verification Commands

```bash
# Run Analytics unit, security red-team, eval, and API integration tests
backend/.venv/bin/python -m pytest -c backend/pytest.ini \
  backend/tests/unit/test_analytics_ingestion.py \
  backend/tests/unit/test_analytics_planner_executor_security.py \
  backend/tests/unit/test_analytics_security_redteam.py \
  backend/tests/unit/test_analytics_evaluation.py \
  backend/tests/integration/test_analytics_api_e2e.py -v

# Run deterministic evaluation suite and write report under evaluation/results/
PYTHONPATH=backend backend/.venv/bin/python -m evaluation.analytics_agent.runner --write-report

# Run reproducible 10-step synthetic CSV + XLSX demo
PYTHONPATH=backend backend/.venv/bin/python -m evaluation.analytics_agent.demo
```
