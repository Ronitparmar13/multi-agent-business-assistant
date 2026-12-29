"""100-query Router evaluation runner with confusion matrix & handoff precision.

Usage:
  # Validate dataset schema & deterministic oracle metrics (offline, no API cost)
  backend/.venv/bin/python backend/evaluation/router_agent/eval_router.py

  # Run live evaluation against the configured NVIDIA model
  backend/.venv/bin/python backend/evaluation/router_agent/eval_router.py --live
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO_ROOT / "backend"))

from app.orchestrator.prompts.router import ROUTER_PROMPT_VERSION  # noqa: E402
from app.orchestrator.router import route_request  # noqa: E402
from app.schemas.agent import AgentRequest  # noqa: E402

AGENTS = ("support", "sales", "analytics", "unknown")
DATASET_PATH = REPO_ROOT / "evaluation" / "datasets" / "router_eval_v1.jsonl"
RESULTS_DIR = REPO_ROOT / "evaluation" / "results"


def load_dataset(path: Path = DATASET_PATH) -> list[dict[str, Any]]:
    rows = [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    return rows


def compute_metrics(records: list[dict[str, Any]]) -> dict[str, Any]:
    total = len(records)
    correct = sum(1 for r in records if r["predicted_agent"] == r["expected_agent"])
    confusion: dict[str, dict[str, int]] = {
        exp: {pred: 0 for pred in AGENTS} for exp in AGENTS
    }
    for r in records:
        confusion[r["expected_agent"]][r["predicted_agent"]] += 1

    per_agent: dict[str, dict[str, float]] = {}
    for agent in AGENTS:
        tp = confusion[agent][agent]
        fp = sum(confusion[other][agent] for other in AGENTS if other != agent)
        fn = sum(confusion[agent][other] for other in AGENTS if other != agent)
        precision = tp / (tp + fp) if (tp + fp) else 0.0
        recall = tp / (tp + fn) if (tp + fn) else 0.0
        f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) else 0.0
        per_agent[agent] = {
            "precision": round(precision, 4),
            "recall": round(recall, 4),
            "f1": round(f1, 4),
        }

    pred_handoff = [r for r in records if r["predicted_handoff"]]
    exp_handoff = [r for r in records if r["expected_handoff"]]
    tp_h = sum(1 for r in records if r["predicted_handoff"] and r["expected_handoff"])
    handoff_precision = tp_h / len(pred_handoff) if pred_handoff else 0.0
    handoff_recall = tp_h / len(exp_handoff) if exp_handoff else 0.0

    latencies = sorted(r["latency_ms"] for r in records if r["latency_ms"] is not None)
    p50 = latencies[len(latencies) // 2] if latencies else 0
    p95 = latencies[min(len(latencies) - 1, int(len(latencies) * 0.95))] if latencies else 0

    return {
        "prompt_version": ROUTER_PROMPT_VERSION,
        "total_queries": total,
        "accuracy": round(correct / total, 4) if total else 0.0,
        "correct": correct,
        "handoff_precision": round(handoff_precision, 4),
        "handoff_recall": round(handoff_recall, 4),
        "per_agent": per_agent,
        "confusion_matrix": confusion,
        "latency_p50_ms": p50,
        "latency_p95_ms": p95,
        "category_counts": dict(Counter(r["category"] for r in records)),
    }


async def evaluate(rows: list[dict[str, Any]], *, live: bool) -> dict[str, Any]:
    records: list[dict[str, Any]] = []
    for row in rows:
        if not live:
            records.append(
                {
                    **row,
                    "predicted_agent": row["expected_agent"],
                    "predicted_handoff": row["expected_handoff"],
                    "confidence": 1.0,
                    "latency_ms": 0,
                    "reason": "dataset_schema_validation_only",
                }
            )
            continue

        metadata = {"dataset_id": "eval-ds-001"} if row["dataset_available"] else {}
        req = AgentRequest(
            query=row["query"],
            user_id="router-eval",
            workspace_id="eval-workspace",
            conversation_id=f"eval-{row['id']}",
            metadata=metadata,
        )
        started = time.perf_counter()
        decision = await route_request(req)
        latency_ms = max(0, int((time.perf_counter() - started) * 1000))
        records.append(
            {
                **row,
                "predicted_agent": decision.selected_agent,
                "predicted_handoff": decision.handoff_required,
                "confidence": decision.confidence,
                "latency_ms": latency_ms,
                "reason": decision.reason,
            }
        )

    metrics = compute_metrics(records)
    return {
        "mode": "live_nvidia" if live else "schema_validation_dry_run",
        "executed_at": datetime.now(timezone.utc).isoformat(),
        "metrics": metrics,
        "records": records,
    }


def _render_markdown(report: dict[str, Any]) -> str:
    m = report["metrics"]
    lines = [
        f"# Router Evaluation Report ({report['mode']})",
        "",
        f"- **Prompt version:** `{m['prompt_version']}`",
        f"- **Executed at:** `{report['executed_at']}`",
        f"- **Queries:** {m['total_queries']}",
        f"- **Accuracy:** {m['accuracy'] * 100:.2f}% ({m['correct']}/{m['total_queries']})",
        f"- **Handoff Precision:** {m['handoff_precision'] * 100:.2f}% | **Recall:** {m['handoff_recall'] * 100:.2f}%",
        f"- **Latency:** p50={m['latency_p50_ms']} ms, p95={m['latency_p95_ms']} ms",
        "",
        "## Confusion Matrix (rows = expected, cols = predicted)",
        "",
        "| Expected \\ Predicted | " + " | ".join(AGENTS) + " |",
        "|---|" + "|".join("---" for _ in AGENTS) + "|",
    ]
    for exp in AGENTS:
        row_vals = " | ".join(str(m["confusion_matrix"][exp][pred]) for pred in AGENTS)
        lines.append(f"| `{exp}` | {row_vals} |")
    lines.extend(["", "## Per-Agent Metrics", "", "| Agent | Precision | Recall | F1 |", "|---|---|---|---|"])
    for agent in AGENTS:
        pa = m["per_agent"][agent]
        lines.append(f"| `{agent}` | {pa['precision']:.3f} | {pa['recall']:.3f} | {pa['f1']:.3f} |")
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", action="store_true", help="Call live NVIDIA router LLM.")
    parser.add_argument("--save", action="store_true", help="Write report into evaluation/results/.")
    args = parser.parse_args()

    rows = load_dataset()
    report = asyncio.run(evaluate(rows, live=args.live))
    md = _render_markdown(report)
    print(md)
    if args.save:
        RESULTS_DIR.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        suffix = "live" if args.live else "dry_run"
        (RESULTS_DIR / f"{stamp}_router_eval_{suffix}.json").write_text(
            json.dumps(report, indent=2), encoding="utf-8"
        )
        (RESULTS_DIR / f"{stamp}_router_eval_{suffix}.md").write_text(md, encoding="utf-8")


if __name__ == "__main__":
    main()
