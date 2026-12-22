# Analytics Agent & Safe Code Execution Architecture

## 1. Data Flow

```mermaid
flowchart LR
    UI["React Analytics Workspace"] --> API["FastAPI /api/v1/analytics"]
    API --> AUTH["JWT Verifier + Analytics RBAC"]
    AUTH --> ING["CSV/XLSX Validator & Parser"]
    ING --> STORE["Workspace-Hashed File Storage"]
    ING --> DB["SQLAlchemy analytics_datasets / analytics_queries"]
    API --> PLAN["LLM Planner (app.core.llm)"]
    PLAN --> GUARD["Pre/Post Safety + Schema Validation"]
    GUARD --> CACHE["Workspace+SHA256+Plan Cache"]
    CACHE --> SBX["Isolated Worker (python -I / Docker)"]
    SBX --> EXEC["Allowlisted Pandas Executor + Chart Builder"]
    EXEC --> API
```

## 2. Primary vs Defense-in-Depth Security Boundaries

1. **Primary boundary — Deterministic Plan Interpreter:** The LLM never produces executable Python. It emits a strict `extra="forbid"` Pydantic `AnalysisPlan` (`summary`, `aggregate`, `group_aggregate`, `top_n`, `filter_rows`, `time_series`, `compare`, `correlation`, `missing_values`, `distribution`, `anomaly_detection`, `distinct_counts`). `app.tools.analytics.operations` executes only explicitly implemented pandas functions with validated column names and `regex=False` string matching. Zero `eval()`, `exec()`, `compile()`, dynamic imports, `df.query()`, `df.eval()`, or user-controlled `getattr()`.
2. **Secondary boundary — Isolated Sandbox Worker (`sandbox.py` / `_sandbox_worker.py`):**
   - `subprocess` mode (default): launches `sys.executable -I` with a minimal environment stripped of all application secrets (`NVIDIA_API_KEY`, `DATABASE_URL`, `AUTH_JWT_*`, `SMTP_*`), ephemeral `0o700` working directory, single `0o400` staged dataset copy, `resource.setrlimit(RLIMIT_CPU)` and `RLIMIT_FSIZE` (plus `RLIMIT_AS` on Linux), wall-clock timeout with `SIGKILL` process-group termination, bounded stdout/stderr, and a `sys.addaudithook` policy guard blocking network sockets, subprocess spawning, forks, writes outside tmpdir, and reads of sensitive paths (`.env`, `/.ssh/`, `/proc/*/environ`, `/etc/passwd`, `/etc/shadow`, macOS `/private/etc/passwd`, other `storage/uploads` files).
   - `docker` mode (optional): `--network=none --read-only --tmpfs /tmp:rw,noexec,nosuid,size=64m --cap-drop=ALL --security-opt=no-new-privileges --user=65534:65534 --pids-limit=32 --memory=... --cpus=1.0`. Fails closed when Docker is unavailable.
3. **Known sandbox limitations (explicitly documented):**
   - On macOS ARM64, OpenBLAS/NumPy reserve large virtual address mappings, so `RLIMIT_AS` is enforced strictly on Linux and omitted on macOS to prevent benign startup crashes; wall-clock timeout, `RLIMIT_CPU`, `RLIMIT_FSIZE`, and output-size limits remain active on macOS.
   - `subprocess` mode shares the host OS kernel; production deployments serving untrusted multi-tenant files should enable `ANALYTICS_SANDBOX_MODE=docker` (or gVisor/Firecracker microVMs) with a pre-pulled image containing `pandas` and `openpyxl`.
   - In-memory LRU query cache (`cache.py`) is per-process; multi-worker deployments can replace or back it with Redis while retaining the identical workspace+SHA256+plan key format.

## 3. Prompt-Injection & Data-Exposure Controls

- Only bounded sanitized schema metadata (up to 60 columns, 3 short sanitized samples capped at 36 chars) is sent to the LLM — never full datasets.
- XML-like delimiter tags (`<UNTRUSTED_DATASET_SCHEMA>`, `<USER_QUESTION>`, `<SYSTEM>`) are stripped from untrusted inputs before prompt assembly.
- Raw dataset contents, customer emails, and raw query text are never written to application logs or `audit_logs.details`.
- CSV exports prefix cells starting with `=`, `+`, `-`, `@`, `\t`, `\r` with `'` to neutralize spreadsheet formula injection.
- XLSX uploads are scanned before `openpyxl` opens them for zip bombs (uncompressed bytes, compression ratio, member count), encrypted entries, path traversal members, macro payloads (`vbaProject.bin`), missing OOXML structure, and XML `<!DOCTYPE`/`<!ENTITY` declarations.

## 4. Database Schema (`20251221_0005`)

- `analytics_datasets`: workspace-scoped metadata, opaque `storage_key`, `content_sha256`, `file_type` CHECK (`csv`|`xlsx`), positive size / non-negative row/col CHECKs, `schema_json`, `profile_json`, soft-delete `status` (`ready`|`deleted`).
- `analytics_queries`: workspace-scoped query history with FK cascade to `analytics_datasets`, `status` CHECK (`success`|`clarification_needed`|`unsupported`|`rejected_unsafe`|`failed`), `normalized_plan_json`, `cache_key`, bounded `result_meta_json` / `result_payload_json`, `model_used`, `prompt_version`, `latency_ms`, sanitized error fields.

## 5. Project Subsystem Boundaries

- **Implemented in this branch:** Analytics Agent, Safe Code Execution, Analytics API, `20251221_0005` migration, React Analytics Workspace, Analytics evaluation suite & demo.
- **Unchanged / outside scope:** Support RAG agent, Sales Agent workflow & frozen eval datasets, main Router/Orchestrator (`route_request`), shared conversation memory, human-handoff queue UI, and unified streaming chat UI.
- **UI worksheet metadata note:** Names such as `Read_Me` / `READ_ME` observed during testing come from the uploaded Excel workbook's own worksheet metadata (`dataset.sheet_name` / `dataset.available_sheets`), not hardcoded repository strings. Selected-dataset badge rendering uses `resolveDisplayedSheet(ds, selectedId, activeSheet)` so transient worksheet switching never mutates persisted `ds.sheet_name` metadata and never bleeds across datasets.
