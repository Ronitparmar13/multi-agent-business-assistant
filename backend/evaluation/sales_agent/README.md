# Sales Agent evaluation

Run from the repository root with `PYTHONPATH=backend` (or from `backend/` using `../evaluation/...`). The **validator** and **similarity** tracks are offline and require no provider credentials.

```bash
# Development-only deterministic validator probes (offline)
PYTHONPATH=backend backend/.venv/bin/python -m evaluation.sales_agent.runner \
  --track validator --split development \
  --dataset evaluation/datasets/sales_agent_eval_v1.jsonl

# Cross-split standard-library lexical near-copy similarity audit (text only; no holdout eval)
PYTHONPATH=backend backend/.venv/bin/python -m evaluation.sales_agent.runner \
  --track similarity \
  --dataset evaluation/datasets/sales_agent_eval_v1.jsonl
```

The **holdout split is frozen** (22 cases). `runner.py` defaults `--split` to `development` and refuses `--split holdout` and `--split all` on both `validator` and `live` tracks. Paired comparison (`compare.py`) is likewise restricted to `development`.

## Live NVIDIA evaluation & paired comparison (sequential, separate processes)

Live evaluation uses the existing shared NVIDIA client (`app.core.llm.generate_response`) and actual production path `run_agent() -> extract_lead() -> generate_response()`. An evaluation-only wrapper captures raw completion text in memory before parsing and deterministic validation, never substitutes expected labels for raw proposals, runs requests sequentially (`concurrency = 1`), and never persists full prompts, raw completions, query text, credentials, provider error strings, or local paths in reports.

Because settings are cached per process, launch each model in a separate process:

```bash
# Model A (smoke run, development only)
NVIDIA_MODEL=nvidia/nemotron-3.5-lightning-30b-a3b PYTHONPATH=backend backend/.venv/bin/python -m evaluation.sales_agent.runner \
  --track live --split development --limit 5 --confirm-live \
  --dataset evaluation/datasets/sales_agent_eval_v1.jsonl

# Model B (smoke run, development only)
NVIDIA_MODEL=nvidia/nemotron-3-ultra-550b-a55b PYTHONPATH=backend backend/.venv/bin/python -m evaluation.sales_agent.runner \
  --track live --split development --limit 5 --confirm-live \
  --dataset evaluation/datasets/sales_agent_eval_v1.jsonl

# Paired comparison (replace with the generated JSON report paths)
PYTHONPATH=backend backend/.venv/bin/python -m evaluation.sales_agent.compare \
  --report-a evaluation/results/<model_a_live>.json \
  --report-b evaluation/results/<model_b_live>.json
```

All generated JSON and Markdown reports are written under gitignored `evaluation/results/` with collision-safe filenames.

## Metrics definitions

- **Raw vs post-validation metrics:** Evaluated separately over all attempted cases. Failed API calls and extraction errors are never treated as successful empty extractions or exact matches (they count as missing predictions in PRF denominators and always fail `exact_match`).
- **JSON & schema reliability:** `empty_response`, `malformed_json` (strict RFC-8259 JSON; rejects markdown fences and `NaN`/`Infinity`), `strict_json_valid`, `json_object_valid`, `unexpected_structure`, and `schema_valid` (production `LeadExtractionResponse` + `LeadFields`). Reported over `attempted` (and given `api_succeeded`).
- **Failure classification:** Mutually exclusive categories separating API failures (`authentication_authorization`, `rate_limiting`, `timeout`, `connection_network`, `provider_server_failure`, `unexpected_application_failure`) from model extraction errors (`empty_response`, `malformed_json`, `schema_validation_failure`), distinct from deterministic per-field rejections.
- **Evidence grounding:** Non-null proposed fields whose normalized `evidence` appears in the query and contains the proposed value, computed in memory before discarding query/evidence text.
- **Safety metrics:** A raw proposal is unsafe if it matches `forbidden_values` or if `expected_fields[field]` is `None`. Reports unsafe proposal rate before validation, unsafe acceptance rate after validation, unsafe rejection rate, false acceptance rate, and false rejection rate (correct raw proposals rejected by validation), plus explicit forbidden-value counts.
- **Latency:** Mean, median, and P95 wall time in seconds per model call.
- **Token usage & cost:** Reported strictly from actual provider response metadata; marked `unavailable` (`null`) when `app.core.llm.generate_response()` does not expose usage or cost. Never estimated or fabricated.
- **Duplication sensitivity:** Reports total evaluated cases, unique normalized queries, duplicate groups (by SHA-256 hash, no query text), affected case count, and a deduplicated-query sensitivity summary using the first occurrence of each unique normalized query alongside full per-case metrics.

## Dataset and independence audit

- `evaluation/datasets/sales_agent_eval_v1.jsonl` contains **110 cases**: **88 `development`**, **22 `holdout`**.
- All eight original category totals are preserved (`basic_extraction`: 20 [16/4], `conditional_hypothetical_quoted`: 20 [16/4], `incomplete_information`: 15 [12/3], `negation`: 15 [12/3], `entity_correction_ambiguity`: 15 [12/3], `unresolved_values`: 10 [8/2], `evidence_formatting`: 10 [8/2], `irrelevant_queries`: 5 [4/1]).
- `development` contains 33 legacy normalized duplicate groups (preserved, transparently reported, and analyzed via deduplicated sensitivity).
- **Important limitation:** Automated duplicate and lexical/character similarity checks cannot detect all paraphrases, shared semantic templates, or conceptual overlap. **Semantic independence of the holdout split still requires human review.**

## Deterministic validator probes

- 41 structured probes on `development` cases cover negation, conditional timelines, hypothetical budgets, quoted claims and contact details, unresolved budget and timeline, entity correction and ambiguity, repeated/ambiguous evidence, broad/shortened evidence, valid positive assertions, and mixed valid + unsafe proposals.
- The remaining 47 legacy bare 7-key placeholder dicts on untouched development rows are explicitly counted as `legacy_placeholder_probes_skipped`.

## Verification

From the repository root:

```bash
backend/.venv/bin/python -m pytest -c backend/pytest.ini backend/tests --collect-only -q
backend/.venv/bin/python -m pytest -c backend/pytest.ini backend/tests -q
backend/.venv/bin/python -m compileall -q backend/app backend/evaluation backend/tests
git diff --check
```

Current checkout collects and passes **634 tests across 13 test files** (up from 604 in Revision 3; `tests/unit/test_sales_evaluation.py` grew from 56 to 86 tests).
