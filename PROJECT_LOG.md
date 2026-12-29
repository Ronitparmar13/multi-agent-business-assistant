# Project Log

## 2026-12-18 — Sales Agent PR #2 Final Minor Fixes (`feature/sales-agent-implementation` -> `develop`)

> Note: `PROJECT_LOG.md` did not previously exist in the repository (`main`, `develop`, or `feature/sales-agent-implementation`); initialized here to record the PR #2 audit fixes and CI investigation.

### 1. Direct Extraction Input-Size Validation Fix
- **File:** `backend/app/agents/sales_agent/extraction.py` (`extract_lead()`)
- **Change:**
  - Imported the canonical `MAX_QUERY_LENGTH` (`10_000`) from `app.schemas.agent` so the direct extraction entry point enforces the same limit as `AgentRequest` without duplicating the constant.
  - Added an O(1) raw input length check (`len(query) > MAX_QUERY_LENGTH`) immediately after `isinstance(query, str)` and before `query.strip()`, `build_extraction_messages()`, and `generate_response()`.
  - Oversized inputs return `LeadExtractionResult(status="failed", errors=[f"Request query exceeds maximum length of {MAX_QUERY_LENGTH} characters."])`, preserving the existing return/error contract and leaving blank/non-string validation (`"Request query is empty."`) and valid-input extraction unchanged.

### 2. New Regression Tests
- **File:** `backend/tests/unit/test_sales_extraction.py`
- **Added 9 test cases (3 test functions):**
  - `test_extract_lead_rejects_invalid_or_max_blank_query_without_calling_llm` (4 parametrized cases: `None`, `123`, `["My name is Asha Patel."]`, `" " * 10_000`): confirms existing empty/invalid input error contract (`"Request query is empty."`) and zero LLM calls.
  - `test_extract_lead_accepts_exact_max_query_length` (1 case: exactly `10_000` characters): confirms queries at the boundary succeed and pass through to `generate_response()`.
  - `test_extract_lead_rejects_oversized_query_without_calling_llm` (4 parametrized cases: `10_001` chars, whitespace-padded `> 10_000` chars whose stripped length is `< 10_000`, `10_001` spaces, `25_000` chars): confirms rejection with `"Request query exceeds maximum length of 10000 characters."` before `build_extraction_messages()` or `generate_response()` is called.

### 3. Automated CI Investigation and Workflow Setup
- **Investigation findings:**
  - No `.github/` or `.github/workflows/` directory existed on `main`, `develop`, or `feature/sales-agent-implementation`.
  - GitHub REST API inspection of `Ronitparmar13/multi-agent-business-assistant` PR #2 (head commit `7e8bff950fb35e0af62865758c16ebbf365fe05c`, approved by `kay2005-12`) reported `workflows.total_count == 0`, `workflow_runs.total_count == 0`, `check_runs.total_count == 0`, and `statuses.total_count == 0` (`state: "pending"`).
  - Public branch metadata for `develop` and `main` reported `protected: False` with `required_status_checks.enforcement_level: "off"` and `rules/branches/develop` returned `[]` (note: direct `/branches/develop/protection` returned `401 Requires authentication`).
  - **Root cause:** GitHub showed no workflow runs or status checks because no CI workflow or status check provider was configured in the repository.
- **Action taken:**
  - Added `.github/workflows/backend-tests.yml` (`Backend CI` / `Backend Tests (Python 3.12)`).
  - Runs on `ubuntu-latest` for `pull_request` and `push` on `develop` and `main`, plus `workflow_dispatch`, with read-only `contents: read` permissions and per-ref concurrency cancellation.
  - Uses Python 3.12 (`actions/setup-python@v5` with pip cache keyed on `backend/requirements.lock`), installs `backend/requirements.txt` (`-r requirements.lock`), and runs `python -m pytest` in `backend/` with `DATABASE_URL: "sqlite:///:memory:"` and `NVIDIA_API_KEY: ""`.
  - **Secrets / environment requirements:** None. All backend tests use in-memory/temp SQLite and mocked LLM responses (`tests/conftest.py` and test fixtures), so no repository secrets or `.env` file are needed.
  - **Important:** Adding the workflow file locally does not create a passing CI check on GitHub. The changes must be committed and pushed to `origin/feature/sales-agent-implementation` so GitHub Actions triggers on PR #2 (`pull_request` `synchronize`) and reports a live check run.

### 4. Verification Results (Local `backend/.venv`, Python 3.12.14)
- **Direct-extraction boundary & validation tests:**
  - Command: `.venv/bin/python -m pytest tests/unit/test_sales_extraction.py -k "blank_query or invalid_or_max_blank_query or exact_max_query_length or oversized_query" -v`
  - Result: **12 passed, 174 deselected** (3 existing blank-query cases + 9 new cases).
- **Sales Agent test suite:**
  - Command: `.venv/bin/python -m pytest tests/unit/test_sales_agent.py tests/unit/test_sales_clause_classifier.py tests/unit/test_sales_extraction.py tests/unit/test_sales_extraction_regressions.py tests/unit/test_sales_scoring.py tests/unit/test_sales_validation_hardening.py`
  - Result: **505 passed** (previous baseline: 496 passed; +9 new cases).
- **Complete backend test suite:**
  - Command: `.venv/bin/python -m pytest` (with `DATABASE_URL="sqlite:///:memory:"` and `NVIDIA_API_KEY=""` matching CI, as well as default env)
  - Result: **548 passed** (previous baseline: 539 passed; +9 new cases).

---

## 2026-12-21 — Analytics Agent & Safe Code Execution (`feature/analytics-agent`)

### Objective & Prerequisite Gate
- Implement the complete **Analytics Agent and Safe Code Execution** specialist for WeIntern Team 2.
- Verified PR #3 (`6d18fbe`) was merged into `origin/develop` (`af1889c`) after `git fetch origin`, fast-forwarded local `develop`, and created branch `feature/analytics-agent` (no commits/pushes made).

### Key Architectural Decisions
1. **Strict Non-Executable Planning:** Reused canonical `app.core.llm.generate_response` with `ANALYTICS_MODEL` defaulting to `SUPPORT_NVIDIA_MODEL`. The LLM outputs strictly validated `AnalysisPlan` JSON (`extra="forbid"`), never executable Python.
2. **Allowlisted Pandas Engine:** Implemented 12 deterministic operations (`summary`, `aggregate`, `group_aggregate`, `top_n`, `filter_rows`, `time_series`, `compare`, `correlation`, `missing_values`, `distribution`, `anomaly_detection`, `distinct_counts`), 12 filter operators (`regex=False`), and 8 aggregations inside `backend/app/tools/analytics/operations.py`.
3. **Defense-in-Depth Sandbox:** Default isolated `python -I` worker (`_sandbox_worker.py` / `sandbox.py`) with secret-free env, ephemeral `0o700` dir, `0o400` dataset copy, `RLIMIT_CPU`, `RLIMIT_FSIZE`, Linux `RLIMIT_AS`, wall-clock `SIGKILL` timeout, bounded stdout, and `sys.addaudithook` blocking network/subprocess/fork/sensitive reads/outside writes. Optional hardened `docker` runner fails closed when unavailable.
4. **Shared Contracts & Least-Privilege RBAC:** Reused `ActorContext`, `authorize_actor`, `AgentRequest`, `AgentResult`, `Citation`, `DatabaseRateLimiter`, and `record_audit_event`. Restricted upload/query/delete to explicit analytics roles (`viewer` read-only, `analyst` upload/query, `admin`/`owner`/`business_owner` full access including delete; `sales_rep` alone denied analytics).
5. **Dependencies:** Added `pandas>=2.2.3,<3`, `openpyxl>=3.1.5,<4`, and `python-multipart>=0.0.18,<1` to `backend/requirements.in` and locked cleanly in `backend/requirements.lock` (`pandas==2.3.3`, `openpyxl==3.1.5`, `et-xmlfile==2.0.0`, `pytz==2026.6`, `python-multipart==0.0.37`) without bumping any existing packages. No new frontend npm dependencies were added; charts render Plotly-compatible `ChartSpec` JSON as interactive accessible SVG (`bar`, `line`, `pie`, `histogram`, `scatter`) with SVG download and Plotly JSON copy.
6. **Path-Scoped Body Limit:** Preserved the strict `64 KiB` JSON request body cap on all Sales and non-upload routes; raised cap to `ANALYTICS_MAX_UPLOAD_SIZE_MB` (+256 KiB framing overhead) strictly on `POST /api/v1/analytics/datasets`.

### Shared Files Modified & Impact Assessment
- `backend/app/core/constants.py`, `backend/app/core/config.py`: additive Analytics constants/settings only (`test_config.py` unaffected).
- `backend/app/database/models.py`: added `AnalyticsDataset` and `AnalyticsQuery` ORM tables (existing `Lead`, `FollowUpDraft`, `AuditLog`, `RateLimitBucket` untouched).
- `backend/alembic/versions/20251221_0005_add_analytics_tables.py`: additive migration chaining from `20251219_0004`.
- `backend/app/api/dependencies.py`: added optional `analytics_llm_fn`, `analytics_storage_dir`, `analytics_query_cache` app.state hooks.
- `backend/app/main.py`: registered `analytics_router`, added `DELETE` to CORS methods, scoped upload body cap strictly to `POST /api/v1/analytics/datasets`.
- `.gitignore`: ignored `storage/uploads/*` (preserving `.gitkeep`).
- `.env.example`: documented Analytics env vars (never edited `.env`).
- `frontend/src/App.tsx`, `frontend/src/styles.css`: added workspace switcher between Sales Agent and Analytics Agent sharing the existing memory-only Bearer JWT.

### Issues Caught & Fixed During Iterative Loops
1. Duplicate-edit bug when appending Analytics ORM models to `models.py` (matched `updated_at` in 3 tables) — immediately caught and cleaned to a single canonical definition.
2. Excel formula cell test: `=SUM(1,2)` written by `openpyxl` creates an uncached formula cell returning `None` under `data_only=True` (confirming formulas are never evaluated). Updated test to verify literal formula-like string `+SUM(1,2)` is neutralized to `'+SUM(1,2)` on CSV export.
3. **Red-team catch:** On macOS, `os.path.realpath("/etc/passwd")` resolves to `"/private/etc/passwd"`, bypassing the initial exact-set check in `_sandbox_worker._install_audit_guard`. Hardened to `resolved.endswith(("/etc/passwd", "/etc/shadow"))` plus `/proc/*/environ` and cross-dataset `storage/uploads` blocking.
4. **Planner hardening:** Added strict RFC 8259 `parse_constant` rejection of `NaN`/`Infinity` in `_extract_json_object` and stripped `<UNTRUSTED_DATASET_SCHEMA>`, `<USER_QUESTION>`, and `<SYSTEM>` delimiter tags case-insensitively in `build_planner_messages`.
5. **Eval ground-truth bug:** `_check_ground_truth` summed raw string-typed CSV columns before numeric coercion (`a03`, `a05`); fixed with `pd.to_numeric`, bringing deterministic ground-truth evaluation to **18/18 (100%)**.

### Known Limitations & Out-of-Scope Subsystems
- `RLIMIT_AS` is enforced on Linux; omitted on macOS ARM64 where OpenBLAS/NumPy virtual address reservations trigger false startup failures.
- Default `subprocess` sandbox shares the host OS kernel; production multi-tenant deployments should use `ANALYTICS_SANDBOX_MODE=docker` (or microVMs).
- In-memory query cache is per-process.
- Main Router (`route_request`), Support RAG `AgentRequest` wrapper, conversation memory, streaming chat UI, and human-handoff queue remain outside this task's scope.
- Pre-existing local baseline notes: 2 `test_sales_api_e2e.py` loopback SMTP socket tests fail inside the restricted command sandbox (`PermissionError`), and 1 `test_follow_up_email.py` test reads local `.env` `SALES_DRAFT_MODEL`. Not caused by Analytics Agent changes.

---

## 2026-12-21 — Analytics Planner Live Failure Root-Cause Fix (`feature/analytics-agent`)

### Root Causes Proven (via code trace + live `nvidia/nemotron-3.5-lightning-30b-a3b` probe)
1. **Strict `null` rejection on non-nullable optional defaults (4/4 live queries failed):** Live probe proved `nvidia/nemotron-3.5-lightning-30b-a3b` returned valid JSON with the exact 19 keys, **not** malformed JSON, but emitted `"anomaly_method": null` on all 4/4 queries (`literal_error`) and `null` instead of `[]` for `filters`, `group_by`, `aggregations`, and `target_columns` on `"Identify missing values."` (`list_type`). `prompts.py` (`analytics_planner_v1`) did not explicitly forbid `null` for non-nullable defaulted fields.
2. **Deterministic fallback unreachable on validation/empty errors:** `try_deterministic_plan()` was only called inside `except ValueError` / `except Exception` around the LLM call — never before calling the LLM, and never on empty content or JSON/schema `ValidationError`. `"Show dataset statistics."` was also missing from the regex set.
3. **Opaque diagnostic errors:** `except (json.JSONDecodeError, ValueError, ValidationError)` collapsed all failures into `error_code="invalid_plan"` with zero structured logging of exception class, Pydantic `(loc, type)`, or correlation `request_id`.

### Fixes Implemented
- `backend/app/agents/analytics_agent/prompts.py`: bumped to `analytics_planner_v2`, added explicit non-null JSON type rules + 3 compact examples + `ANALYTICS_PLANNER_REPAIR_SYSTEM_PROMPT`.
- `backend/app/agents/analytics_agent/planner.py`:
  - Added pre-LLM deterministic fast path (`try_deterministic_plan`) for narrowly anchored unambiguous intents (`summary`, `missing_values`, `dataset statistics`) executing strictly AFTER the pre-LLM unsafe-intent gate and straight through typed `AnalysisPlan` → sandbox → pandas executor (`model_used="deterministic_fast_path"`).
  - Added `_strip_null_optional_defaults()` dropping explicit JSON `null` ONLY for non-nullable defaulted keys (`filters`, `group_by`, `aggregations`, `target_columns`, `anomaly_method`, `anomaly_threshold`, `chart`, `include_table`, `limit`, `confidence`, `chart.chart_type`); preserves `extra="forbid"`, required fields, and invalid non-null rejection.
  - Added bounded 1-retry repair loop (`MAX_PLANNER_ATTEMPTS = 2`) passing only sanitized `(loc, type, msg)` feedback.
  - Implemented safe diagnostic codes (`provider_unavailable`, `provider_empty_response`, `invalid_json`, `plan_schema_validation_failed`, `unsupported_operation`, `unknown_column`) with structured logging including `request_id` and exception class (never raw LLM content/secrets/dataset rows).
- `backend/app/agents/analytics_agent/schemas.py`, `service.py`, `backend/app/api/routes/analytics.py`: threaded `request_id` and surfaced optional `diagnostic_code` (`sandbox_execution_failed` for sandbox failures).
- `backend/app/tools/analytics/operations.py`: enriched `summary` output with `median` and `std` for numeric columns.
- `frontend/src/types/analytics.ts`, `frontend/src/features/analytics/AnalyticsResultsPanel.tsx`: surfaced optional `diagnostic_code` in provenance metadata.
- `backend/tests/unit/test_analytics_planner_remediation.py`: added 13 regression tests (including exact live Nemotron `null`-default replay and `caplog` logger handling after Alembic `fileConfig`).

### Verification Results
- Analytics suite: **62 passed** (49 existing + 13 new).
- Full backend regression: **832 passed, 3 failed** (exact same 3 pre-existing baseline failures).
- Frontend checks: lint, typecheck, **13/13** Vitest tests, and build passed.
- Live 7-query verification against `nvidia/nemotron-3.5-lightning-30b-a3b` + isolated `python -I` subprocess sandbox: **7/7 passed** with exact pandas ground-truth and table/chart parity.

---

## 2026-12-21 — Final Audit Condition Remediation: Worksheet Badge Propagation (`feature/analytics-agent`)

### Root Cause & Documentation Clarification
- **Confirmed UI bug:** `AnalyticsWorkspace` updated `activeSheet` when the user switched Excel worksheets in the preview dropdown, but `DatasetManagerPanel` rendered `ds.sheet_name` (the persisted default worksheet metadata on the `datasets` list item), ignoring `activeSheet` for the currently selected dataset. Additionally, switching datasets left the prior dataset's `activeSheet`/`preview` in state until the fetch resolved, deleting the selected dataset did not reset `activeSheet`, switching sheets left stale query results on screen, and out-of-order async `getDataset()` responses could overwrite a newer selection.
- **`READ_ME` / `Read_Me` clarification:** Repository grep confirmed zero hardcoded occurrences of `READ_ME`/`Read_Me` in source, docs, or tests. Those names come solely from the uploaded Excel workbook's own worksheet metadata (`dataset.sheet_name` / `dataset.available_sheets`).

### Files Modified
- `frontend/src/features/analytics/analyticsUtils.ts`: added `resolveDisplayedSheet()` and single-object `DatasetSelectionState` transition helpers (`beginDatasetSelection`, `applyDatasetLoaded`, `applyDatasetLoadFailed`, `applyUploadedDatasetSelection`, `applyPreviewLoaded`, `clearDeletedDatasetSelection`).
- `frontend/src/features/analytics/DatasetManagerPanel.tsx`: updated dataset badge and worksheet `<select>` to read `resolveDisplayedSheet(ds, selectedId, activeSheet)` so only the selected dataset reflects transient `activeSheet` changes while leaving `datasets` metadata untouched (`data-testid="dataset-sheet-badge-${ds.id}"`).
- `frontend/src/features/analytics/AnalyticsWorkspace.tsx`: consolidated selection state into `DatasetSelectionState`, added `selectionSeqRef` to drop stale out-of-order `getDataset`/`getPreview` responses, cleared stale preview/query results on switch, restored last loaded sheet on failed sheet load, and reset state cleanly on deletion.
- `frontend/src/features/analytics/DatasetManagerPanel.test.ts` (new): Vitest regression tests rendering `DatasetManagerPanel` via `react-dom/server` (`renderToStaticMarkup`) across the exact production state transitions.
- `docs/architecture/analytics_agent.md`: added clarification note on workbook worksheet metadata and `resolveDisplayedSheet`.

### Implementation Decision
- Kept persistent server metadata (`datasets` array) completely immutable during worksheet browsing; derived the selected dataset's displayed badge via `resolveDisplayedSheet(ds, selectedId, activeSheet)` and consolidated `selectedId`, `selectedDetail`, `activeSheet`, `activeProfile`, and `preview` into one atomic `DatasetSelectionState` to prevent conflicting/bleeding state. Did not add a per-dataset sheet cache map or new npm dependencies.

### Regression Tests Added (`DatasetManagerPanel.test.ts`)
- Initial worksheet selection (`Read_Me`).
- Switching `Read_Me` → `Sales_Transactions` (immediate badge update; loading state hides stale `Read_Me` preview; `workbookA.sheet_name` remains `"Read_Me"`).
- Switching to `Product_Catalog` and `Regional_Targets` (badge, `<select>`, and preview all match).
- Switching to a second dataset (`ds-b`) with no bleed of `Regional_Targets` while loading or after load, preserving `ds-a` default `"Read_Me"`.
- Returning to `ds-a` cleanly initializes its persisted default `"Read_Me"`.
- Failed sheet load restores the previously loaded worksheet badge and preview; deleting the selected dataset clears `activeSheet` and preview state.

### Actual Verification Results
- Frontend Vitest: **4 test files, 15 passed** (`salesApi.test.ts`: 5, `analyticsApi.test.ts`: 4, `analyticsUtils.test.ts`: 4, `DatasetManagerPanel.test.ts`: 2).
- Frontend lint (`eslint .`), typecheck (`tsc --noEmit`), production build (`vite build`, `291.93 kB` JS / `87.65 kB` gzip): **all passed**.
- Analytics backend suite: **62 passed**. (No backend files were modified in this pass; prior full backend suite run was `832 passed, 3 pre-existing baseline failures`.)
- `git diff --check`: **passed**.

---

## 2026-12-21 — Upload/Deletion Transaction Consistency & Security Audit (`feature/analytics-agent`)

### Issues Found & Fixed
1. **Upload orphan file on DB commit failure (`routes/analytics.py`, `service.py`):**
   - Previously, `upload_dataset()` cleaned up only if `create_dataset()` (flush) raised, silently swallowing cleanup errors (`except Exception: pass`), and `upload_dataset_endpoint` committed via `_commit_or_503()` with zero orphan cleanup on commit failure.
   - Added `verify_upload_commit_state()` (fresh session lookup against `db.get_bind()`), `cleanup_uncommitted_upload()`, and `_delete_orphan_file_logged()`. On `SQLAlchemyError` during `db.commit()`, the endpoint rolls back and deletes the uploaded file **only** when DB absence is positively verified (`"absent"`). If the row is actually present (`"committed"`) or verification fails (`"unknown"`), the file is **preserved** and a structured `analytics.dataset.upload_commit_ambiguous` warning logs `workspace`, `dataset_id`, `storage_key`, `file_type`, and `request_id`.
2. **Deletion removed file & cache BEFORE DB commit (`service.py`, `routes/analytics.py`):**
   - Previously, `remove_dataset()` unlinked the physical file and invalidated the cache before `delete_dataset_endpoint` called `_commit_or_503(db)`. A commit failure would leave a live `ready` DB row pointing to a permanently deleted file.
   - Reordered deletion so DB soft-delete (`status='deleted'`) commits **first** (both in `remove_dataset(commit=True)` default and `delete_dataset_endpoint` using `commit=False` so the delete audit row commits in the same transaction). If commit fails, DB rolls back and both file and cache remain intact. Only **after** commit succeeds does `finalize_deleted_dataset_cleanup()` invalidate cache and unlink the file. If unlink fails, the dataset stays soft-deleted/inaccessible, structured warning `analytics.dataset.file_cleanup_pending` is logged, and a best-effort `audit_logs` record (`action='analytics.dataset.file_cleanup'`, `outcome='pending'`, opaque `storage_key`, `file_type`, `error_type`) is persisted for safe operator retry.
3. **Deleted-dataset leakage in query detail & CSV export (`service.py`, `routes/analytics.py`):**
   - `export_query_result_csv()` and `get_query_detail_endpoint()` checked `get_query_record()` without verifying the parent dataset was still active (`include_deleted=False`). Both now require an active workspace-scoped dataset (`404` once soft-deleted). `export_query_result_csv()` also validates `columns`/`rows` types, checks `record.workspace_id == ws and record.dataset_id == dataset.id`, and sanitizes the `Content-Disposition` filename token.
4. **Storage-path validation hardening (`validation.py`, `ingestion.py`, `service.py`):**
   - Changed `_STORAGE_KEY_RE` from `^...$` to `\A...\Z` to reject trailing `\n` bypasses.
   - Checked `ws_raw.is_symlink()` and `candidate_raw.is_symlink()` **before** calling `.resolve()` so intra-workspace and cross-workspace symlinks cannot evade detection.
   - Added `ws_dir == base_resolved` and `candidate.parent != ws_dir` assertions, added `if not path.is_file()` guard in `delete_stored_dataset_file()`, and added `validate_storage_key_file_type()` in `get_dataset_profile`, `get_dataset_preview`, and `run_dataset_query`.

### Files Modified / Added
- `backend/app/tools/analytics/validation.py`
- `backend/app/agents/analytics_agent/ingestion.py`
- `backend/app/agents/analytics_agent/service.py`
- `backend/app/api/routes/analytics.py`
- `backend/tests/integration/test_analytics_transaction_consistency.py` (new, 6 tests)

### Verification Results
- `test_analytics_transaction_consistency.py` + all Analytics unit/security/eval/API tests + `test_support_agent_compatibility.py`: **72 passed in 10.78s** (6 new + 62 Analytics + 4 Support compatibility).
- `compileall` and `git diff --check`: passed.
- Sales Agent, Support Agent, migrations, JWT auth, frontend, `.env`, and frozen eval datasets were untouched.

### Remaining Risks
- Because local filesystem writes and SQL transactions do not share a two-phase commit protocol, an `"unknown"` upload commit failure or a failed post-delete file unlink requires periodic operator reconciliation using the logged/audited `storage_key` and `dataset_id` (an automated background orphan-reaper job is not yet built).
- `verify_upload_commit_state` opens a short-lived fresh session on the same engine; under complete database outage it conservatively returns `"unknown"` and preserves the file rather than risking data loss.

---

## Router Agent Hardening Audit (`feature/router-hardening`, 2026-12-28)

### Objective
Independently audit, fix, and thoroughly test Nayana's merged Router Agent integration (PR #5 / `84389d2`) without rewriting the architecture or altering shared contracts (`AgentRequest`, `AgentResult`, `RoutingDecision`, `AgentState`).

### Confirmed Root Causes & Fixes
1. **Unenforced `decision.handoff_required` (`backend/app/orchestrator/dispatch.py`):**
   - Previously, `dispatch_agent()` only returned a handoff when `selected_agent == "unknown"`. Known specialists (`support`, `sales`, `analytics`) still executed even when `handoff_required=True`.
   - Fixed by enforcing `if decision.handoff_required:` before calling any specialist, preserving `selected_agent`, `handoff_to="main_router"`, `handoff_reason`, `confidence=0.0`, and `metadata["routing"]`. Also added explicit `_ALLOWED_AGENTS` allowlist check and `actor.actor_id == request.user_id` check for Analytics.
2. **Inconsistent mixed-intent / prompt-injection handling (`backend/app/orchestrator/prompts/router.py`, `backend/app/orchestrator/router.py`):**
   - Bumped `ROUTER_PROMPT_VERSION` from `1.0.0` to `1.1.0`. Added explicit mixed-intent & prompt-injection rules treating override/secret-disclosure text as untrusted data rather than a second specialist intent, plus compact examples with clean diagnostic reasons.
   - Wrapped trusted context (`dataset_available`) in `<TRUSTED_ROUTING_CONTEXT>` and sanitized untrusted query text by stripping delimiter tags before wrapping in `<USER_MESSAGE>`.
3. **Strict JSON/type validation & async safety (`backend/app/orchestrator/router.py`):**
   - Rejects prose outside a single JSON object (permits one clean fenced ```` ```json ```` block), rejects `NaN`/`Infinity`/`-Infinity`, rejects boolean/string/null `confidence` and non-boolean `handoff_required`, strips control chars and clamps `reason` to 240 chars, wraps synchronous `generate_response()` in `asyncio.to_thread()`, and logs only `error_type` and `prompt_version` (never raw queries or tracebacks).
4. **Confidence propagation contract (`backend/app/orchestrator/dispatch.py`):**
   - Root cause of `confidence: 0.0` on live Support/Sales responses: `dispatch_agent()` dropped `decision.confidence`, while `support_agent/adapter.py` and `sales_agent/agent.py` hardcode `confidence=0.0` (only Analytics returns `execution.confidence`).
   - Contract established without inventing scores or overwriting specialist confidence: `AgentResult.confidence` carries the specialist's own reported confidence (`0.0` when unreported or on handoff), and `AgentResult.metadata["routing"]` preserves the original `RoutingDecision` (including `confidence`).
5. **Flushed Analytics query history not committed via unified Chat API (`backend/app/api/routes/chat.py`):**
   - `create_query_record()` calls `session.flush()` without `commit()`, clearing `session.new`/`dirty`/`deleted`. `send_chat_message()` now commits when `db.new or db.dirty or db.deleted or (result.selected_agent == AgentName.ANALYTICS and db.in_transaction())`, rolls back safely on error, and logs only `error_type` + `request_id` on HTTP `503`.

### Files Modified / Added
- `backend/app/orchestrator/prompts/router.py`
- `backend/app/orchestrator/router.py`
- `backend/app/orchestrator/dispatch.py`
- `backend/app/api/routes/chat.py`
- `backend/tests/unit/test_router.py`
- `backend/tests/unit/test_dispatch.py`
- `backend/tests/unit/test_orchestrator.py`
- `backend/tests/integration/test_chat_api_e2e.py` (new)
- `docs/architecture/router_agent.md` (new)
- `PROJECT_ARCHITECTURE.md`, `PROJECT_LOG.md`

### Verification Results
- Targeted Router/Dispatch/Orchestrator/Chat E2E tests: **64 passed, 0 failed, 1 warning**.
- Full backend suite (`compileall` + `pytest`): **903 passed, 2 failed in sandbox** (both loopback SMTP `PermissionError` tests inside standard sandbox); re-running those 2 SMTP tests outside the sandbox passed (**2 passed**), confirming **905/905 backend tests passing**.
- `alembic current` (PostgreSQL): `20251221_0005 (head)`.
- Frontend: `npm run lint`, `npm run typecheck`, `npm test` (**4 files, 15 tests passed**), and `npm run build` all passed.
- Live API checks (`http://127.0.0.1:8000`): `/health/live` = `200`, `/health/ready` = `200`, `/docs` = `200`, unauthenticated `POST /api/v1/chat/messages` = `401`.
- Live NVIDIA classification probe (11/11 passed) and live `run_orchestrator()` specialist probe (6/6 passed: Support RAG returned 5 citations and 7-day policy answer; Sales extracted lead fields with 70/100 completeness; Analytics without dataset handed off cleanly; pure injection handed off with empty answer; mixed injection+Support and injection+Sales routed to their legitimate specialists with clean diagnostic reasons).

### Remaining Limitations
- Support adapter and Sales agent still return specialist `confidence=0.0`; callers read router confidence from `metadata["routing"]["confidence"]`.
- `POST /api/v1/chat/messages` does not yet have a dedicated `rate_limit_chat_per_window` configuration key.
- Cold Support RAG load hit HuggingFace HEAD timeouts before falling back to cache (~2m42s) and emitted ChromaDB telemetry signature warnings.
- Conversation memory and persistent human-handoff queue UI remain separate pending milestones.

---

## End-to-End Project Completion & Admin Testing/QA Platform (`feature/e2e-project-completion`, 2026-12-29)

### Objective
Build directly on top of `feature/router-hardening` (`7044abb`) to complete the integrated Multi-Agent AI Business Assistant: unified Router & Chat frontend, Admin-only Testing & QA Operations Console (backed by strict admin-gated diagnostics APIs), Support RAG lazy initialization & untrusted-context delimiting, durable Chat rate limiting, synthetic Analytics fixtures, safe macOS/Linux startup scripts, automated tests, and documentation.

### Key Deliverables Implemented
1. **Backend Integration & Hardening:**
   - Added `get_current_principal()` in `backend/app/api/dependencies.py` (with `get_current_actor()` delegating cleanly to it).
   - Added durable Chat rate limiting (`rate_limit_chat_per_window=60` in `backend/app/core/config.py`, wired via `_limit_chat` in `backend/app/api/routes/chat.py`, reusing `rate_limit_buckets` with no migration needed).
   - Updated `backend/app/agents/support_agent/src/retriever.py` for lazy thread-safe ChromaDB initialization + read-only `get_knowledge_base_status()` (reports 6 PDFs, 96 indexed chunks without loading PyTorch/HuggingFace); updated `nodes.py` to skip LLM calls on empty retrieval and delimit `<UNTRUSTED_SUPPORT_DOCS>` / `<CUSTOMER_QUESTION>`.
   - Added `backend/app/agents/analytics_agent/fixtures.py` containing 4 deterministic synthetic CSV datasets (`sales_demo.csv`, `monthly_revenue.csv`, `regional_performance.csv`, `customer_orders.csv`).
   - Added Admin-only QA API (`backend/app/api/routes/admin_qa.py`, `backend/app/api/schemas/admin_qa.py`), registered in `backend/app/main.py`: `/principal`, `/status`, `/security-checks` (serialized with `asyncio.Lock`), `/sales/extract-preview` (zero DB writes), and `/synthetic-datasets`. Every route requires verified JWT + `admin` role (`HTTP 403` otherwise) and exposes zero secrets.
2. **Frontend Workspaces (`frontend/src/`):**
   - Added unified **Router & Chat** workspace (`types/chat.ts`, `services/chatApi.ts`, `features/chat/ChatWorkspace.tsx`) wired to `POST /api/v1/chat/messages` with optional Analytics dataset context, router vs specialist confidence display, citations, handoff banners, and session-only transcript note.
   - Added admin-only **Testing & QA** console (`types/adminQa.ts`, `services/adminQaApi.ts`, `features/admin/`) with Overview, Router (15 scenarios), Support (8 questions), Sales (non-destructive preview + explicit `<dialog>` persist confirm), Analytics (synthetic fixture download/upload confirm, profile, 10 QA scenarios, charts, formula-safe CSV export, session-only cleanup), Security (principal + live `401` probes + backend suite), E2E Tests, and Execution History (JWT-redacted JSON + formula-safe CSV exports).
   - Updated `frontend/src/App.tsx` (4-tab navigation with `Testing & QA` gated to `admin`), `frontend/src/styles.css`, and `frontend/index.html` `<title>`.
3. **Scripts, Fixtures & Docs:**
   - Added `scripts/start_dev.sh`, `scripts/stop_dev.sh` (POSIX-safe macOS/Linux, PID-tracked in gitignored `.run/`), `scripts/generate_test_fixtures.py`, and regenerated `evaluation/fixtures/analytics/*.csv`.
   - Added `LOCAL_DEVELOPMENT.md`, `docs/architecture/testing_qa_console.md`; updated `README.md`, `PROJECT_ARCHITECTURE.md`, and `.gitignore`.

### Verification Results
- Backend `compileall` + full `pytest`: **912 passed, 2 failed inside sandbox** (loopback SMTP `PermissionError`); re-running those 2 SMTP tests outside sandbox passed (**2 passed**), confirming **914/914 backend tests passing**.
- `alembic current` (live PostgreSQL): `20251221_0005 (head)`.
- Docker staging stack: `maba-sales-postgres` (healthy, `127.0.0.1:5432`) and `maba-sales-mailpit` (healthy, `127.0.0.1:1025`, UI `http://127.0.0.1:8025` = `200`).
- Live Support KB status check: 6 PDFs present, `chroma.sqlite3` present (1,130,496 bytes), **96 chunks indexed**.
- Frontend: `npm run lint`, `npm run typecheck`, `npm test` (**7 files, 24 tests passed**), and `npm run build` all passed.
- Live backend unauthenticated probes: `GET /api/v1/admin/qa/status` = `401`, `POST /api/v1/chat/messages` = `401`.
- Live browser verification (`http://localhost:5173`): `/health/ready` via Vite proxy returned `200 OK` (`{"status":"ok","database":"ok"}`), title rendered as `Multi-Agent AI Business Assistant — WeIntern Team 2`, invalid JWT submission returned `401 Unauthorized` with alert banner `Invalid or expired authentication token.`, zero console errors.

### Remaining Limitations
- Playwright is not installed locally (`NO_PLAYWRIGHT`); authenticated interactive browser journeys (login with real admin JWT -> clicking every QA tab) should be run in-browser with a valid IdP/dev admin JWT once configured.
- Persistent cross-session conversation memory, streaming chat responses, and persistent human-handoff queue UI remain separate future milestones.
- `/usr/local/bin/gh` fails on this Mac (`bad CPU type in executable: gh`), so the PR targeting `develop` must be opened via the GitHub compare URL.

---

## Google OAuth 2.0 / OIDC, Handoff Queue, KB Manager, SSE Streaming & 100-Q Router Eval (`feature/final-oauth-and-platform`, 2026-12-29)

### Objective
Finalize WeIntern Team 2's Multi-Agent AI Business Assistant against the official Team 02 project proposal (PDF pp. 6–8, 24), replacing manual Bearer JWT paste with Google OAuth 2.0 / OIDC (PKCE + `HttpOnly` sessions) while preserving backward-compatible Bearer JWT verification for API tests and CI.

### Key Deliverables Implemented
1. **Database Migration `20251229_0006` (revises `20251221_0005`):**
   - Added `users`, `workspaces`, `workspace_memberships`, `oauth_states`, `user_sessions`, `handoffs`, and `knowledge_docs` tables (SQLite + PostgreSQL compatible).
2. **Google OAuth 2.0 / OIDC & Dual Auth (`backend/app/core/oauth.py`, `backend/app/api/routes/auth.py`, `backend/app/api/dependencies.py`):**
   - Authorization Code + PKCE (`S256`), hashed single-use DB-backed CSRF `state`, OIDC `nonce`, Google JWKS RS256 ID token verification, `email_verified=true` requirement, personal workspace provisioning (`owner`, `sales_rep`), strict `OAUTH_ADMIN_EMAILS` allowlist (`admin` + `OAUTH_ADMIN_DEFAULT_WORKSPACE_ID`), opaque SHA-256-hashed `HttpOnly; SameSite=Lax` sessions, workspace switching, and logout revocation. Zero new Python/npm dependencies required (`httpx`, `pyjwt`, `cryptography`, `pymupdf` already installed).
3. **Human Hand-off Queue (`backend/app/api/routes/handoffs.py`, `HandoffQueueTab.tsx`):**
   - Automatic `HandoffTicket` persistence on `handoff_required=True` (fixed uncommitted SQLite write-lock after `db.flush()` in `_persist_post_run`!) plus manual Chat **Talk to human** escalation and Admin/Owner `open` -> `in_review` -> `resolved` | `dismissed` queue management.
4. **Admin Knowledge Base Manager (`backend/app/services/kb_service.py`, `backend/app/api/routes/kb.py`, `KnowledgeBaseTab.tsx`):**
   - PDF magic-byte validation, encrypted/empty PDF rejection, `pymupdf` extraction, ChromaDB chunking/upsert sharing the lazy lock in `retriever.py`, bundled PDF deletion protection, and full cleanup on uploaded PDF delete.
5. **SSE Streaming Chat, Safe Markdown & Inline Upload (`backend/app/api/routes/chat.py`, `ChatWorkspace.tsx`, `SafeMarkdown.tsx`):**
   - `POST /api/v1/chat/stream` emits live `status` (`routing` -> `dispatching`), `agent_result` / `handoff`, `error`, and `done` events. Added XSS-safe inline Markdown rendering (`**bold**`, code, lists) and inline CSV/XLSX upload in Chat.
6. **100-Query Labelled Router Evaluation (`evaluation/datasets/router_eval_v1.jsonl`, `backend/evaluation/router_agent/eval_router.py`):**
   - Live NVIDIA prompt `1.1.0` run saved to `evaluation/results/20261229T144634Z_router_eval_live.{json,md}`: **97.00% accuracy (97/100)**, **Handoff Precision 93.75%**, **Handoff Recall 100.00%**, `p50=1175 ms`, `p95=5295 ms`.
7. **Full-Stack Docker Deployment (`docker-compose.yml`, `backend/Dockerfile`, `frontend/Dockerfile`, `frontend/nginx.conf`).**
8. **Frontend Google OAuth Login & Security Preservation (`App.tsx`, `authApi.ts`, `platformApi.ts`):**
   - Primary **Sign in with Google** button with honest unconfigured setup hint; optional dev Bearer JWT panel gated behind `VITE_ENABLE_DEV_TOKEN_LOGIN` (disabled in Docker prod builds); `credentials: "include"` used strictly in OAuth cookie-session mode (`credentials: "omit"` preserved for Bearer JWT mode!).

### Verification Results
- Backend `compileall` + full `pytest`: **915 passed, 2 failed in sandbox** (loopback SMTP `PermissionError`); re-running those 2 SMTP tests outside sandbox passed (**2 passed**), confirming **917/917 backend tests passing**.
- `alembic upgrade head` on live PostgreSQL: **`20251229_0006 (head)`**.
- Frontend: `npm run lint` (`0 errors, 0 warnings`), `npm run typecheck`, `npm test` (**9 files, 27 tests passed**), and `npm run build` all passed.
- Live 100-query NVIDIA Router eval: **97.00% accuracy (97/100)**, **93.75% handoff precision**, **100.00% handoff recall**.
- Live hot-reloaded backend checks: `/api/v1/auth/providers` returned `google.enabled=false` (with setup hint, zero secrets), `/api/v1/handoffs` = `401`, `/api/v1/admin/kb/documents` = `401`.

### Remaining Notes
- Configure `GOOGLE_OAUTH_CLIENT_ID`, `GOOGLE_OAUTH_CLIENT_SECRET`, and `OAUTH_ADMIN_EMAILS` in `.env` (or secret manager) to activate live Google sign-in.
- Reconcile Alembic heads and `retriever.py` / `chat.py` when merging Nayana's unmerged `origin/feature/router-agent` (`d175b70`) memory branch.
- Playwright browser automation, deployed public staging URL, slide deck, and final team report remain submission tasks (PDF p. 24).
