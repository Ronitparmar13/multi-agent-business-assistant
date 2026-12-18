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
