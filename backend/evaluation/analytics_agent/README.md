# Analytics Agent Evaluation Suite

Dedicated synthetic evaluation dataset and ground-truth runner for the **Analytics Agent**.

> These metrics are completely separate from the frozen Sales Agent evaluation datasets (`sales_agent_eval_v1/v2.jsonl`) and Support RAG evaluation dataset.

## Dataset

- Path: `evaluation/datasets/analytics_agent_eval_v1.jsonl` (18 cases)
- Categories: revenue, orders, products, regions, comparison, time series, missing values, anomalies, correlation, distribution, customers, filtering, summary, clarification, unsupported, and unsafe/prompt-injection rejection.
- Synthetic data generator: `backend/evaluation/analytics_agent/dataset.py` (18 B2B sales rows, missing discounts, 1 exact duplicate row, May revenue spike anomaly, multi-sheet XLSX workbook).

## Running

```bash
# Deterministic offline evaluation (CI-safe, no NVIDIA API key required)
PYTHONPATH=backend backend/.venv/bin/python -m evaluation.analytics_agent.runner --write-report

# Live NVIDIA planner evaluation (requires NVIDIA_API_KEY in environment/.env)
PYTHONPATH=backend backend/.venv/bin/python -m evaluation.analytics_agent.runner --live --write-report

# Reproducible 10-step end-to-end synthetic demo (CSV + XLSX)
PYTHONPATH=backend backend/.venv/bin/python -m evaluation.analytics_agent.demo
```

Reports written to `evaluation/results/` are gitignored.
