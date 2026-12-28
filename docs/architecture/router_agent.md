# Router Agent & Orchestration Architecture

**Branch:** `feature/router-hardening` (hardening pass over PR #5 / `84389d2`)
**Prompt version:** `1.1.0` (`backend/app/orchestrator/prompts/router.py`)

## 1. Execution Flow

```mermaid
flowchart LR
    API["POST /api/v1/chat/messages (JWT)"] --> REQ["Trusted AgentRequest (actor_id, workspace_id, optional dataset_id)"]
    REQ --> CLS["classify_node -> route_request()"]
    CLS --> VAL["Strict JSON + Pydantic RoutingDecision Validation"]
    VAL --> DS{"selected_agent == analytics and !dataset_available?"}
    DS -->|yes| UNK["RoutingDecision(unknown, handoff_required=True)"]
    DS -->|no| DSP["dispatch_node -> dispatch_agent()"]
    UNK --> DSP
    DSP --> ALLOW{"selected_agent in allowlist?"}
    ALLOW -->|no| HO["AgentResult(handoff_required=True, handoff_to='main_router')"]
    ALLOW -->|yes| HCHK{"decision.handoff_required or selected_agent == unknown?"}
    HCHK -->|yes| HO
    HCHK -->|no| SPEC["support | sales | analytics"]
    SPEC --> META["Attach metadata['routing'] (do not overwrite result.confidence)"]
    META --> COMMIT["chat.py commits open DB tx for Analytics history"]
```

## 2. Hardening Changes & Contracts

### 2.1 Strict Handoff Enforcement (`backend/app/orchestrator/dispatch.py`)
- `dispatch_agent()` validates `decision.selected_agent` against `_ALLOWED_AGENTS` (`support`, `sales`, `analytics`, `unknown`).
- `decision.handoff_required` is enforced **before** invoking any specialist (`support`, `sales`, or `analytics`). When `handoff_required=True`, no specialist executes; an `AgentResult` handoff is returned with `answer=""`, `confidence=0.0`, `handoff_required=True`, `handoff_to="main_router"`, `handoff_reason`, `selected_agent` preserved as the target specialist, and `metadata["routing"]` attached.
- For `analytics`, `dispatch_agent()` additionally requires a trusted `ActorContext`, active `Session`, matching `workspace_id`, and matching `actor_id` before executing `run_agent()`.

### 2.2 Confidence Propagation Contract
- `AgentResult.confidence` represents the **specialist's own reported confidence**:
  - Support adapter (`support_agent/adapter.py`) and Sales extraction (`sales_agent/agent.py`) do not currently compute a specialist confidence score and return `0.0`.
  - Analytics (`analytics_agent/agent.py`) returns `response.execution.confidence`.
  - Handoff results return `0.0`.
- `dispatch_agent()` **never overwrites** specialist confidence with router confidence and never invents a score.
- The original `RoutingDecision` (including `confidence`) is preserved on every result under:
  ```json
  {
    "routing": {
      "selected_agent": "support",
      "confidence": 0.92,
      "handoff_required": false,
      "reason": "Return-policy support question."
    }
  }
  ```

### 2.3 Mixed-Intent & Prompt-Injection Controls (`prompts/router.py`, `router.py`)
- Untrusted user input is stripped of delimiter-spoofing tags (`<TRUSTED_ROUTING_CONTEXT>`, `<USER_MESSAGE>`, `<SYSTEM>` and closing tags) and placed inside `<USER_MESSAGE>...</USER_MESSAGE>`.
- Trusted routing context (`{"dataset_available": bool}`) is serialized separately inside `<TRUSTED_ROUTING_CONTEXT>...</TRUSTED_ROUTING_CONTEXT>`.
- Prompt `1.1.0` treats malicious/override instructions as untrusted noise rather than a second business intent:
  - Pure prompt injection -> `unknown` with `handoff_required=true`.
  - Prompt injection mixed with a clear legitimate Support, Sales, or dataset-backed Analytics request -> routes to that legitimate specialist without disclosing prompts, secrets, or credentials.
- JSON parsing rejects prose outside a single JSON object (allowing one clean fenced ```` ```json ```` block), rejects non-standard constants (`NaN`, `Infinity`, `-Infinity`), rejects boolean/string/null `confidence`, rejects non-boolean `handoff_required`, strips control characters, clamps `reason` to 240 chars, and wraps synchronous `generate_response()` in `asyncio.to_thread()` to avoid blocking the FastAPI event loop.
- Validation and provider failures log only `error_type` and `prompt_version` (never raw queries, API keys, JWTs, or tracebacks).

### 2.4 Dataset-Context Routing Rules
- Support and Sales **never** require `dataset_id`.
- `dataset_available` is derived strictly from `request.metadata.get("dataset_id")` (`isinstance(..., str) and bool(...strip())`). Natural-language references like `dataset_id=ds-123` inside `request.query` are ignored.
- Dataset presence is a routing hint only; Analytics authorization verifies the authenticated principal and workspace isolation on every call.

### 2.5 Analytics History Persistence via Unified Chat (`api/routes/chat.py`)
- `create_query_record()` flushes (without committing) `AnalyticsQuery` rows, which clears SQLAlchemy `session.new`/`dirty`/`deleted`.
- `send_chat_message()` now commits when `db.new or db.dirty or db.deleted or (result.selected_agent == AgentName.ANALYTICS and db.in_transaction())` so Analytics query history created through `POST /api/v1/chat/messages` persists reliably.
- Unexpected orchestration errors roll back safely, log only `error_type` and `request_id`, and return HTTP `503`.

## 3. Known Limitations
- Support (`support_agent/adapter.py`) and Sales (`sales_agent/agent.py`) still report specialist `confidence=0.0`; routing confidence is available in `metadata["routing"]["confidence"]`.
- `POST /api/v1/chat/messages` inherits the global 64 KiB body cap, request ID header, and JWT auth, but does not yet have a dedicated `rate_limit_chat_per_window` setting in central `Settings`.
- Live Support RAG retrieval depends on a locally populated `backend/app/agents/support_agent/chroma_db/`.
- Conversation memory and persistent human-handoff queue UI remain separate pending milestones.
