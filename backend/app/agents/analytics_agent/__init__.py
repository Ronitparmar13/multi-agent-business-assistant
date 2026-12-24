"""Analytics Agent specialist package.

Exports are loaded lazily to avoid importing the full Analytics application
when lightweight modules such as the sandbox worker are imported.
"""

from importlib import import_module
from typing import Any


_EXPORTS = {
    # Agent
    "run_agent": "agent",

    # Authorization
    "ANALYTICS_DELETE_ROLES": "auth",
    "ANALYTICS_QUERY_ROLES": "auth",
    "ANALYTICS_READ_ROLES": "auth",
    "ANALYTICS_UPLOAD_ROLES": "auth",
    "AnalyticsAuthorizationError": "auth",
    "AnalyticsRole": "auth",

    # Executor
    "execute_validated_plan": "executor",

    # Ingestion
    "ingest_dataset_bytes": "ingestion",
    "list_xlsx_sheets": "ingestion",

    # Planner
    "plan_analytics_query": "planner",

    # Profiling
    "profile_dataframe": "profiling",

    # Sandbox
    "run_in_sandbox": "sandbox",

    # Schemas
    "AnalysisPlan": "schemas",
    "AnalyticsQueryResponse": "schemas",
    "ChartSpec": "schemas",
    "DatasetPreview": "schemas",
    "DatasetProfile": "schemas",

    # Service
    "DatasetNotFoundError": "service",
    "QueryNotFoundError": "service",
    "export_query_result_csv": "service",
    "get_dataset_preview": "service",
    "get_dataset_profile": "service",
    "remove_dataset": "service",
    "run_dataset_query": "service",
    "upload_dataset": "service",
}

__all__ = list(_EXPORTS)


def __getattr__(name: str) -> Any:
    """Load a package export only when it is requested."""
    module_name = _EXPORTS.get(name)

    if module_name is None:
        raise AttributeError(
            f"module {__name__!r} has no attribute {name!r}"
        )

    module = import_module(f".{module_name}", __name__)
    value = getattr(module, name)

    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(__all__))