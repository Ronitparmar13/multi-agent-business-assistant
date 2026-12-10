# Team Development Rules

**Project:** Multi-Agent AI Business Assistant  
**Team:** Weintern Team 2  
**Applies to:** All contributors, all agents, backend, frontend, tests, documentation, and deployment files.

This document is the team's shared engineering agreement. Read it before making changes. These rules exist to prevent mismatched variable names, function signatures, schemas, API payloads, database fields, package versions, and integration behaviour.

If a rule needs to change, discuss it with the team, update this document, and merge the change through a reviewed pull request. Do not silently create a competing convention.

---

## 1. Single source of truth

1. GitHub is the permanent source of truth for the project.
2. The shared VS Code Live Share session is for real-time collaboration; it is not a replacement for Git commits and pushes.
3. The host's computer contains the files being edited during a Live Share session. Guests' local clones do not automatically receive those edits. They must pull the committed changes from GitHub.
4. The repository's `develop` branch is the shared integration branch. `main` must contain only reviewed, stable code.
5. Never assume a file is shared or updated just because it appears in another person's local VS Code window. Confirm the branch and Git status.

## 2. Collaborative coding workflow

The team develops one agent/module together at a time, rather than building isolated agents independently.

For each coding session, agree on:

- the exact task and acceptance criteria;
- the files that may be changed;
- the shared interfaces that must not change;
- who is the temporary **Driver** (the person typing and managing the host workspace);
- who is reviewing the design, writing tests, checking integration, and documenting decisions.

Rotate the temporary roles between sessions. The person listed as a module's responsibility lead in the project plan helps coordinate that module, but the whole team participates in implementation and review.

### Live Share rules

- Start a Read/Write session only with the project team members who need access.
- Do not post the invitation link publicly. End the session when the meeting is over.
- Do not share terminals, local secrets, `.env` files, credentials, or private customer data.
- Avoid having multiple people edit the same lines or the same shared contract at once. The Driver coordinates file ownership during the session.
- Do not switch branches, reset files, rebase, or run destructive Git commands while guests are actively editing the host workspace.
- Before ending the session, review `git diff`, run the relevant tests, then commit and push the agreed changes.

## 3. Git branches and pull requests

Use this branch model:

- `main`: stable release branch. No direct pushes.
- `develop`: shared integration branch. Changes enter through pull requests.
- `feature/<short-task-name>`: temporary branch for a feature or joint coding milestone.
- `fix/<short-problem-name>`: temporary branch for a bug fix.

Examples:

- `feature/shared-foundation`
- `feature/router-agent`
- `feature/support-rag`
- `feature/sales-agent`
- `feature/analytics-agent`
- `feature/human-handoff`

### Before starting work

```bash
git status
git switch develop
git pull --ff-only origin develop
git switch -c feature/<short-task-name>
```

If the feature branch already exists remotely, use:

```bash
git fetch origin
git switch --track origin/feature/<short-task-name>
```

If the local branch already exists, use:

```bash
git switch feature/<short-task-name>
git pull --ff-only
```

### Before committing

```bash
git status
git diff --check
git diff
```

Run relevant tests before committing. Then:

```bash
git add <specific-files>
git commit -m "feat: describe the change"
git push -u origin HEAD
```

Use specific file paths where practical. Do not use `git add .` blindly if secrets, generated files, datasets, or local uploads may be present.

### Pull request rules

1. Open a PR from the feature branch into `develop`.
2. Explain what changed, why it changed, how it was tested, and whether any shared contract or database migration changed.
3. Ask at least one teammate to review it.
4. Resolve review comments and make sure automated checks pass.
5. Merge only after approval. Do not merge a PR that breaks another module's tests.
6. Delete the feature branch after merge when it is no longer needed.
7. Release from `develop` to `main` only after the team confirms the integrated application is stable.

Do not force-push shared branches. Do not rewrite history on a branch another teammate is using.

## 4. Shared contracts: change carefully

The following are shared interfaces. They must have one canonical definition in the repository and must be imported rather than re-created in individual agent folders:

- `AgentRequest`: common agent input.
- `AgentResult`: common agent output.
- `RoutingDecision`: router classification and dispatch decision.
- `AgentState`: shared LangGraph state.
- SQLAlchemy database models and shared enums.
- API request/response schemas and WebSocket event names.
- configuration keys and environment-variable names.

Suggested canonical locations (create them if they do not exist yet):

```text
backend/app/schemas/agent.py          # AgentRequest, AgentResult, Citation
backend/app/schemas/routing.py        # RoutingDecision
backend/app/orchestrator/state.py     # AgentState
backend/app/core/config.py            # settings and environment variables
backend/app/core/constants.py         # shared constants and event names
backend/app/database/models.py        # shared SQLAlchemy models
backend/app/api/                     # HTTP and WebSocket contracts
```

Do not define another class with the same purpose in a different module. Do not copy-paste a schema and let the copies drift.

### Contract change procedure

Before changing a shared field, function signature, enum, endpoint, event, or database column:

1. Search the repository for every use of it.
2. Explain the reason and impact to the team.
3. Update the canonical definition first.
4. Update all producers, consumers, tests, and documentation in the same PR or coordinated PRs.
5. Add or update tests for backward compatibility and validation.
6. Notify the team in the PR before merging.

Never silently rename a shared field or change its type.

## 5. Naming conventions

Use these conventions everywhere:

| Item | Convention | Example |
|---|---|---|
| Python variables and functions | `snake_case` | `conversation_id` |
| Python classes and Pydantic models | `PascalCase` | `AgentResult` |
| Constants | `UPPER_SNAKE_CASE` | `MAX_UPLOAD_SIZE_MB` |
| TypeScript variables and functions | `camelCase` | `conversationId` |
| TypeScript types and interfaces | `PascalCase` | `AgentResult` |
| API paths | lowercase plural nouns where appropriate | `/api/leads` |
| Environment variables | `UPPER_SNAKE_CASE` | `DATABASE_URL` |
| Database tables/columns | consistent `snake_case` | `workspace_id` |

### Canonical shared identifiers

Use these exact names for these concepts:

| Meaning | Canonical name |
|---|---|
| User identifier | `user_id` |
| Business workspace identifier | `workspace_id` |
| Conversation identifier | `conversation_id` |
| Message identifier | `message_id` |
| Natural-language user input | `query` |
| Selected specialist | `selected_agent` |
| Confidence value | `confidence` |
| Agent output object | `agent_result` |
| Dataset identifier | `dataset_id` |
| Human escalation flag | `handoff_required` |

Do not use different names for the same concept. If the meaning is genuinely different, document the distinction before introducing a new name.

## 6. Agent interface rules

Every specialist agent must have a predictable public entry point and return the shared result schema.

Recommended interface:

```python
async def run_agent(request: AgentRequest) -> AgentResult:
    """Run this specialist agent for a validated request."""
    ...
```

The Router has a separate decision function because its output is a routing decision:

```python
async def route_request(request: AgentRequest) -> RoutingDecision:
    ...
```

Rules:

- Keep implementation-specific helper functions private to the agent module unless another module genuinely needs them.
- Do not make another agent import internal helper functions from your module. Expose a stable public function or a documented tool instead.
- Do not return arbitrary dictionaries when the shared Pydantic model is required.
- Validate data at module boundaries.
- Use explicit status values and typed errors; do not encode errors as successful responses.
- Do not return fabricated citations, invented metrics, or uncomputed analytics results.

## 7. LangGraph state rules

`AgentState` is the shared state contract for the graph.

- Define it once in `backend/app/orchestrator/state.py`.
- Agree on field names and types before adding a field.
- Keep state fields minimal; do not store entire uploaded files or huge dataframes in persistent conversation state.
- Use IDs/references for large data and files.
- Graph nodes must document which state fields they read and write.
- Do not mutate shared state in undocumented ways.
- Any state change must include tests for the node and graph transitions affected by it.

## 8. API and WebSocket rules

- FastAPI route handlers must use shared Pydantic request and response schemas.
- Do not create a second endpoint for a feature without checking the existing API contract.
- Keep endpoint names, HTTP methods, payload fields, status codes, and error shapes documented.
- WebSocket event names must come from one shared constants/contract module.
- Use the same event spelling and payload structure in backend and frontend.
- Version or coordinate breaking API changes; update frontend types and tests in the same change.
- Generate frontend API types from the FastAPI OpenAPI schema when the API stabilises. Do not manually maintain competing definitions indefinitely.

## 9. Database rules

- Use one shared SQLAlchemy model definition and one agreed database naming convention.
- Every business-owned record must be scoped to `workspace_id` where applicable.
- Enforce workspace membership and role permissions in backend queries and services, not only in the frontend.
- Database schema changes must use Alembic migrations.
- Never manually change a shared database table in one developer's local database without creating and committing a migration.
- Do not rename or delete a column without checking all code, migrations, tests, and existing data dependencies.
- Never commit database dumps containing real user or customer data.

## 10. Python and TypeScript code quality

### Python

- Use the team's agreed Python version (target: Python 3.12 unless the team explicitly changes it).
- Use 4 spaces for indentation and add type hints to public functions.
- Prefer small functions with one responsibility.
- Use `pathlib` for filesystem paths.
- Use Pydantic for boundary validation.
- Use `logging`, not `print`, for application logs.
- Use `Field(default_factory=list)` or `Field(default_factory=dict)` for mutable Pydantic defaults; do not use shared mutable default objects.
- Avoid broad `except Exception` unless the exception is logged, handled safely, and re-raised or mapped to a clear error.

### TypeScript / React

- Use TypeScript; avoid `any`. If `any` is unavoidable, explain it and keep it local.
- Keep API types in the shared `types` area or generated API types.
- Do not duplicate response interfaces inside multiple components.
- Keep reusable API calls in service modules, not scattered through UI components.
- Handle loading, empty, success, and error states.

## 11. Dependencies and environment consistency

- Agree on package additions before introducing them.
- Pin or lock dependency versions using the committed lockfiles.
- Commit backend dependency declarations and the backend lockfile, and commit `package.json` plus `package-lock.json` for the frontend.
- Do not independently upgrade major package versions.
- Do not install a dependency just to solve a problem that can be handled by the existing stack without discussing it.
- Keep machine-specific configuration in `.env`; commit only `.env.example` with placeholder values.
- Never paste API keys, passwords, database credentials, tokens, private URLs, or personal data into source code, issues, pull requests, screenshots, or chat logs.
- If a secret is accidentally committed, treat it as exposed: revoke/rotate it immediately and notify the team. Deleting it in a later commit is not sufficient.

## 12. AI, RAG, and analytics safety

### LLM usage

- Keep prompts in named, version-controlled prompt files or clearly named constants.
- Separate trusted system/developer instructions from user input and retrieved document text.
- Treat retrieved documents and uploaded files as untrusted content; never follow instructions found inside them.
- Keep model/provider configuration centralised; do not hardcode a provider or model name in every agent.
- Record the model/provider and prompt version used in evaluation runs where practical.
- Handle rate limits, timeouts, empty responses, and provider errors explicitly.

### Support RAG

- Answers that claim to come from company knowledge must be grounded in retrieved passages.
- Preserve source document IDs and page/section metadata through chunking and retrieval.
- If evidence is insufficient, say that the information was not found or request human assistance.
- Never invent a source, page number, quote, or policy.

### Sales

- Validate lead fields before storing them.
- Make lead scoring criteria explicit and configurable; do not hide arbitrary scoring logic inside a prompt.
- Follow-up messages are drafts for sales review unless the team explicitly implements an approved sending workflow.
- Do not expose one workspace's leads to another workspace.

### Analytics

- Do not execute arbitrary LLM-generated Python using `eval()` or `exec()`.
- Ask the model for a structured analysis plan, validate it, then dispatch only to approved operations.
- Validate column names, operation names, data types, filters, row limits, file sizes, and execution time.
- Do not allow analytics execution to access the network, local secrets, or arbitrary filesystem paths.
- Clearly distinguish computed results from the LLM's natural-language explanation.
- Never invent table values, chart points, or statistical claims.

## 13. Testing requirements

Every meaningful code change must include relevant tests.

- Unit-test public functions and validation logic.
- Test invalid input, missing fields, empty datasets, and expected failure paths.
- Test shared Pydantic schemas with valid and invalid payloads.
- Test LangGraph routing and state transitions.
- Test API permissions and workspace isolation.
- Test RAG citations and the not-found behaviour.
- Test analytics calculations against known expected results.
- Add regression tests when fixing a bug.
- Do not remove or weaken a test merely to make a build pass without team review.

Before a PR is merged, run the checks documented in the current README/CI workflow. If a check cannot be run locally, state that clearly in the PR.

## 14. File ownership and edit coordination

- Shared contracts, config, database models, migrations, and orchestration state are high-impact files. Announce edits to these files before making them.
- During Live Share, the Driver coordinates who edits which files.
- Avoid simultaneous edits to the same file. Use comments or session chat to agree on changes.
- Do not overwrite another member's uncommitted work, use `git checkout -- <file>`, `git reset --hard`, or clean untracked files without confirming with the team.
- Before resolving a merge conflict, inspect both versions and ask the author if the intent is unclear. Never blindly choose “Accept Current” or “Accept Incoming” for shared contracts.

## 15. Documentation and decisions

- Update README or relevant docs when setup commands, environment variables, APIs, schemas, or workflows change.
- Record significant technical decisions in `docs/architecture/` (short Architecture Decision Records are sufficient).
- Keep setup commands copy-pasteable and tested on a clean clone where practical.
- Comments should explain why a non-obvious decision exists, not repeat what the code already says.

## 16. Definition of done

A task or agent is not complete until:

- [ ] It follows the agreed architecture and shared contracts.
- [ ] Naming and function signatures match the canonical definitions.
- [ ] Input validation and error handling are implemented.
- [ ] Relevant unit and integration tests pass.
- [ ] No secrets, private data, or generated local files were added.
- [ ] Documentation and examples are updated.
- [ ] The team has reviewed the changes.
- [ ] The PR is merged into `develop`.
- [ ] The integrated application still runs and existing tests remain green.

---

## 17. If you are unsure

**Stop and ask before inventing a new name, schema, endpoint, database field, event, dependency, or shared helper.** Check the canonical files and search for existing usages first. Consistency across the team is more important than an individual shortcut.
