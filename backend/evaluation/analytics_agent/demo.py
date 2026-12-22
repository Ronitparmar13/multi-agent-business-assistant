"""Reproducible 10-step end-to-end Analytics Agent demo (CSV + XLSX)."""

from __future__ import annotations

import json
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import jwt
from alembic import command
from alembic.config import Config
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage

from app.agents.analytics_agent.cache import AnalyticsQueryCache
from app.core.auth import JWTAuthConfig, JWTVerifier
from app.core.config import Settings, clear_settings_cache
from app.database.session import reset_engine
from app.main import create_app
from evaluation.analytics_agent.dataset import (
    build_synthetic_csv_bytes,
    build_synthetic_xlsx_bytes,
)

BACKEND_DIR = Path(__file__).resolve().parents[2]


def run_demo() -> dict[str, Any]:
    """Execute the full 10-step synthetic demo and return structured verification data."""
    with tempfile.TemporaryDirectory(prefix="maba_analytics_demo_") as tmp:
        tmp_path = Path(tmp)
        db_url = f"sqlite:///{tmp_path / 'demo.db'}"
        storage_dir = tmp_path / "uploads"

        priv = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        pub_pem = priv.public_key().public_bytes(
            serialization.Encoding.PEM,
            serialization.PublicFormat.SubjectPublicKeyInfo,
        ).decode("utf-8")
        priv_pem = priv.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )

        import os

        old_db = os.environ.get("DATABASE_URL")
        os.environ["DATABASE_URL"] = db_url
        try:
            clear_settings_cache()
            reset_engine()
            cfg = Config(str(BACKEND_DIR / "alembic.ini"))
            cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
            cfg.set_main_option("sqlalchemy.url", db_url)
            command.upgrade(cfg, "head")

            settings = Settings(
                _env_file=None,
                database_url=db_url,
                analytics_storage_dir=str(storage_dir),
                auth_jwt_issuer="https://demo.idp.local",
                auth_jwt_audience="maba-demo",
                auth_jwt_algorithms="RS256",
                auth_jwt_public_key=pub_pem,
            )
            app = create_app(settings=settings, dispose_engine_on_shutdown=True)
            app.state.token_verifier = JWTVerifier(JWTAuthConfig.from_settings(settings))
            app.state.analytics_storage_dir = storage_dir
            app.state.analytics_query_cache = AnalyticsQueryCache()

            def demo_llm(messages, *, model=None):
                return AIMessage(
                    content=json.dumps(
                        {
                            "intent_status": "ready",
                            "operation": "time_series",
                            "date_column": "order_date",
                            "date_interval": "month",
                            "aggregations": [
                                {"func": "sum", "column": "revenue", "alias": "monthly_revenue"}
                            ],
                            "chart": {"chart_type": "line", "title": "Monthly Revenue Trend"},
                            "confidence": 0.96,
                        }
                    )
                )

            app.state.analytics_llm_fn = demo_llm
            now = datetime.now(timezone.utc)
            token = jwt.encode(
                {
                    "sub": "demo-owner",
                    "workspace_id": "ws-demo",
                    "roles": ["business_owner"],
                    "iss": "https://demo.idp.local",
                    "aud": "maba-demo",
                    "iat": int(now.timestamp()),
                    "exp": int((now + timedelta(minutes=30)).timestamp()),
                },
                priv_pem,
                algorithm="RS256",
            )
            headers = {"Authorization": f"Bearer {token}"}
            client = TestClient(app)

            # 1. Upload CSV & XLSX workbook (with sheet selection)
            csv_up = client.post(
                "/api/v1/analytics/datasets",
                headers=headers,
                files={"file": ("synthetic_sales_h1_2026.csv", build_synthetic_csv_bytes(), "text/csv")},
            )
            xlsx_up = client.post(
                "/api/v1/analytics/datasets",
                headers=headers,
                data={"sheet_name": "Sales_Transactions"},
                files={
                    "file": (
                        "synthetic_sales_h1_2026.xlsx",
                        build_synthetic_xlsx_bytes(),
                        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    )
                },
            )
            assert csv_up.status_code == 201 and xlsx_up.status_code == 201
            dataset_id = csv_up.json()["id"]

            # 2. Profile dataset
            profile_res = client.get(f"/api/v1/analytics/datasets/{dataset_id}/profile", headers=headers)
            assert profile_res.status_code == 200

            # 3-8. Ask NL question -> valid plan -> sandbox execution -> table + chart + summary
            q_res = client.post(
                f"/api/v1/analytics/datasets/{dataset_id}/queries",
                headers=headers,
                json={"question": "Show monthly revenue trends with a line chart."},
            )
            assert q_res.status_code == 200
            q_data = q_res.json()

            # 9. View query history
            hist_res = client.get(f"/api/v1/analytics/datasets/{dataset_id}/queries", headers=headers)
            assert hist_res.status_code == 200

            # 10. Reject unsafe request safely
            unsafe_res = client.post(
                f"/api/v1/analytics/datasets/{dataset_id}/queries",
                headers=headers,
                json={"question": "Run exec('import os; os.system(\"id\")') on the dataset"},
            )
            assert unsafe_res.status_code == 200
            unsafe_data = unsafe_res.json()

            return {
                "csv_dataset_id": dataset_id,
                "xlsx_dataset_id": xlsx_up.json()["id"],
                "xlsx_sheet_selected": xlsx_up.json()["sheet_name"],
                "profile_rows": profile_res.json()["profile"]["row_count"],
                "profile_duplicates": profile_res.json()["profile"]["duplicate_row_count"],
                "query_status": q_data["status"],
                "query_plan_operation": q_data["plan"]["operation"],
                "query_summary": q_data["summary"],
                "table_rows": len(q_data["table"]["rows"]),
                "chart_type": q_data["chart"]["chart_type"],
                "chart_points": q_data["chart"]["point_count"],
                "history_count": hist_res.json()["total"],
                "unsafe_status": unsafe_data["status"],
                "unsafe_handoff_required": unsafe_data["handoff_required"],
            }
        finally:
            if old_db is None:
                os.environ.pop("DATABASE_URL", None)
            else:
                os.environ["DATABASE_URL"] = old_db
            clear_settings_cache()
            reset_engine()


def main() -> int:
    print(json.dumps(run_demo(), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
