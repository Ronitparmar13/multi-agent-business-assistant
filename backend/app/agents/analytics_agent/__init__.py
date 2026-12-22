"""Analytics Agent specialist package."""

from app.agents.analytics_agent.agent import run_agent
from app.agents.analytics_agent.auth import (
    ANALYTICS_DELETE_ROLES,
    ANALYTICS_QUERY_ROLES,
    ANALYTICS_READ_ROLES,
    ANALYTICS_UPLOAD_ROLES,
    AnalyticsAuthorizationError,
    AnalyticsRole,
)
from app.agents.analytics_agent.executor import execute_validated_plan
from app.agents.analytics_agent.ingestion import ingest_dataset_bytes, list_xlsx_sheets
from app.agents.analytics_agent.planner import plan_analytics_query
from app.agents.analytics_agent.profiling import profile_dataframe
from app.agents.analytics_agent.sandbox import run_in_sandbox
from app.agents.analytics_agent.schemas import (
    AnalysisPlan,
    AnalyticsQueryResponse,
    ChartSpec,
    DatasetPreview,
    DatasetProfile,
)
from app.agents.analytics_agent.service import (
    DatasetNotFoundError,
    QueryNotFoundError,
    export_query_result_csv,
    get_dataset_preview,
    get_dataset_profile,
    remove_dataset,
    run_dataset_query,
    upload_dataset,
)

__all__ = [
    "ANALYTICS_DELETE_ROLES",
    "ANALYTICS_QUERY_ROLES",
    "ANALYTICS_READ_ROLES",
    "ANALYTICS_UPLOAD_ROLES",
    "AnalysisPlan",
    "AnalyticsAuthorizationError",
    "AnalyticsQueryResponse",
    "AnalyticsRole",
    "ChartSpec",
    "DatasetNotFoundError",
    "DatasetPreview",
    "DatasetProfile",
    "QueryNotFoundError",
    "execute_validated_plan",
    "export_query_result_csv",
    "get_dataset_preview",
    "get_dataset_profile",
    "ingest_dataset_bytes",
    "list_xlsx_sheets",
    "plan_analytics_query",
    "profile_dataframe",
    "remove_dataset",
    "run_agent",
    "run_dataset_query",
    "run_in_sandbox",
    "upload_dataset",
]
