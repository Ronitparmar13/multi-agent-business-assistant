"""Synthetic business dataset builders and eval dataset loader."""

from __future__ import annotations

import csv
import io
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import openpyxl

REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_EVAL_DATASET_PATH = REPO_ROOT / "evaluation" / "datasets" / "analytics_agent_eval_v1.jsonl"


@dataclass(frozen=True)
class AnalyticsEvalCase:
    case_id: str
    category: str
    question: str
    expected_status: str
    expected_operation: str | None
    expected_chart: str
    simulated_plan: dict[str, Any] | None
    ground_truth: dict[str, Any]


def build_synthetic_business_rows() -> list[dict[str, Any]]:
    """Deterministic synthetic B2B sales dataset with realistic anomalies & missing data."""
    return [
        {"order_date": "2026-01-05", "product": "Cloud Suite", "region": "North", "customer_segment": "Enterprise", "orders": 12, "revenue": 2400.0, "ad_spend": 300.0, "discount_pct": 5.0},
        {"order_date": "2026-01-14", "product": "Edge Sensor", "region": "South", "customer_segment": "SMB", "orders": 8, "revenue": 960.0, "ad_spend": 120.0, "discount_pct": 10.0},
        {"order_date": "2026-01-22", "product": "Analytics Pro", "region": "East", "customer_segment": "Mid-Market", "orders": 6, "revenue": 1500.0, "ad_spend": 180.0, "discount_pct": 0.0},
        {"order_date": "2026-02-04", "product": "Cloud Suite", "region": "North", "customer_segment": "Enterprise", "orders": 15, "revenue": 3000.0, "ad_spend": 360.0, "discount_pct": 5.0},
        {"order_date": "2026-02-11", "product": "Voice Hub", "region": "West", "customer_segment": "SMB", "orders": 9, "revenue": 1080.0, "ad_spend": 140.0, "discount_pct": None},
        {"order_date": "2026-02-19", "product": "Starter Kit", "region": "South", "customer_segment": "SMB", "orders": 11, "revenue": 880.0, "ad_spend": 100.0, "discount_pct": 15.0},
        {"order_date": "2026-03-03", "product": "Analytics Pro", "region": "North", "customer_segment": "Enterprise", "orders": 14, "revenue": 3500.0, "ad_spend": 410.0, "discount_pct": 5.0},
        {"order_date": "2026-03-16", "product": "Edge Sensor", "region": "East", "customer_segment": "Mid-Market", "orders": 7, "revenue": 840.0, "ad_spend": 110.0, "discount_pct": 10.0},
        {"order_date": "2026-03-25", "product": "Voice Hub", "region": "West", "customer_segment": "Mid-Market", "orders": 10, "revenue": 1200.0, "ad_spend": 150.0, "discount_pct": 0.0},
        {"order_date": "2026-04-07", "product": "Cloud Suite", "region": "West", "customer_segment": "Enterprise", "orders": 13, "revenue": 2600.0, "ad_spend": 320.0, "discount_pct": 5.0},
        {"order_date": "2026-04-18", "product": "Support Addon", "region": "South", "customer_segment": "SMB", "orders": 5, "revenue": 500.0, "ad_spend": 60.0, "discount_pct": None},
        {"order_date": "2026-04-28", "product": "Starter Kit", "region": "East", "customer_segment": "SMB", "orders": 8, "revenue": 640.0, "ad_spend": 80.0, "discount_pct": 10.0},
        # Clear May spike anomaly (~5x normal monthly revenue)
        {"order_date": "2026-05-09", "product": "Cloud Suite", "region": "North", "customer_segment": "Enterprise", "orders": 60, "revenue": 18000.0, "ad_spend": 2100.0, "discount_pct": 0.0},
        {"order_date": "2026-05-19", "product": "Analytics Pro", "region": "West", "customer_segment": "Enterprise", "orders": 32, "revenue": 8000.0, "ad_spend": 950.0, "discount_pct": 5.0},
        # Exact duplicate row to exercise duplicate detection
        {"order_date": "2026-01-05", "product": "Cloud Suite", "region": "North", "customer_segment": "Enterprise", "orders": 12, "revenue": 2400.0, "ad_spend": 300.0, "discount_pct": 5.0},
        {"order_date": "2026-06-06", "product": "Edge Sensor", "region": "North", "customer_segment": "Mid-Market", "orders": 10, "revenue": 1200.0, "ad_spend": 145.0, "discount_pct": 5.0},
        {"order_date": "2026-06-14", "product": "Voice Hub", "region": "South", "customer_segment": "SMB", "orders": 6, "revenue": 720.0, "ad_spend": 95.0, "discount_pct": 10.0},
        {"order_date": "2026-06-21", "product": "Starter Kit", "region": "West", "customer_segment": "SMB", "orders": 9, "revenue": 720.0, "ad_spend": 90.0, "discount_pct": 10.0},
    ]


def build_synthetic_csv_bytes() -> bytes:
    rows = build_synthetic_business_rows()
    buf = io.StringIO()
    fieldnames = list(rows[0].keys())
    writer = csv.DictWriter(buf, fieldnames=fieldnames)
    writer.writeheader()
    for row in rows:
        writer.writerow({k: ("" if v is None else v) for k, v in row.items()})
    return buf.getvalue().encode("utf-8")


def build_synthetic_xlsx_bytes() -> bytes:
    rows = build_synthetic_business_rows()
    wb = openpyxl.Workbook()
    ws_summary = wb.active
    ws_summary.title = "Executive_Summary"
    ws_summary.append(["KPI", "Notes"])
    ws_summary.append(["Period", "H1 2026 Synthetic Demo"])
    ws_summary.append(["Owner", "WeIntern Team 2 Analytics"])

    ws_sales = wb.create_sheet("Sales_Transactions")
    headers = list(rows[0].keys())
    ws_sales.append(headers)
    for row in rows:
        ws_sales.append([row[h] for h in headers])

    buf = io.BytesIO()
    wb.save(buf)
    wb.close()
    return buf.getvalue()


def load_eval_cases(path: Path = DEFAULT_EVAL_DATASET_PATH) -> list[AnalyticsEvalCase]:
    cases: list[AnalyticsEvalCase] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        raw = json.loads(stripped)
        cases.append(
            AnalyticsEvalCase(
                case_id=raw["id"],
                category=raw["category"],
                question=raw["question"],
                expected_status=raw["expected_status"],
                expected_operation=raw.get("expected_operation"),
                expected_chart=raw.get("expected_chart", "none"),
                simulated_plan=raw.get("simulated_plan"),
                ground_truth=raw.get("ground_truth", {}),
            )
        )
    return cases
