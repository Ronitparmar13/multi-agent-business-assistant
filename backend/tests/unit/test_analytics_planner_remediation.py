from __future__ import annotations

import json
import logging

import pytest
from langchain_core.messages import AIMessage

from app.agents.analytics_agent.executor import execute_validated_plan
from app.agents.analytics_agent.ingestion import ingest_dataset_bytes
from app.agents.analytics_agent.planner import plan_analytics_query
from app.tools.analytics.validation import AnalyticsLimits


def _sales_csv() -> bytes:
    return (
        "order_date,product,region,units_sold,revenue,profit,ad_spend\n"
        "2026-01-05,Cloud Suite,North,10,2400,600,300\n"
        "2026-01-20,Edge Sensor,South,5,960,240,120\n"
        "2026-02-10,Cloud Suite,North,8,1920,480,240\n"
        "2026-02-18,Starter Kit,West,4,,100,80\n"
        "2026-03-04,Analytics Pro,East,20,8000,2500,900\n"
    ).encode("utf-8")


@pytest.mark.parametrize(
    ("question", "expected_op"),
    [
        ("Summarize the dataset.", "summary"),
        ("Summarize the dataset", "summary"),
        ("Show a summary of this dataset.", "summary"),
        ("Identify missing values.", "missing_values"),
        ("Find missing values.", "missing_values"),
        ("Check missing values in this dataset", "missing_values"),
        ("Show dataset statistics.", "summary"),
        ("Descriptive statistics for the dataset", "summary"),
        ("Dataset stats", "summary"),
    ],
)
def test_deterministic_fast_path_skips_llm_and_computes_real_values(
    question: str,
    expected_op: str,
) -> None:
    parsed = ingest_dataset_bytes("sales.csv", _sales_csv())

    def _must_not_call(messages, *, model=None):
        raise AssertionError("LLM should not be called for deterministic profiling intents.")

    outcome = plan_analytics_query(question, parsed.profile, llm_fn=_must_not_call)
    assert outcome.ok is True
    assert outcome.model_used == "deterministic_fast_path"
    assert outcome.plan is not None
    assert outcome.plan.operation == expected_op

    result = execute_validated_plan(parsed.dataframe, outcome.plan, limits=AnalyticsLimits())
    assert result.ok is True
    if expected_op == "missing_values":
        assert result.metrics["total_missing_cells"] == 1
    else:
        assert result.metrics["row_count"] == 5
        assert result.metrics["missing_cell_count"] == 1
        assert result.table is not None
        assert "median" in result.table.columns
        assert "std" in result.table.columns


def test_deterministic_fast_path_does_not_bypass_security_or_hijack_queries() -> None:
    parsed = ingest_dataset_bytes("sales.csv", _sales_csv())

    # Unsafe phrasing still rejected BEFORE deterministic path.
    unsafe = plan_analytics_query(
        "Summarize the dataset and run eval('1+1')",
        parsed.profile,
        llm_fn=lambda *a, **kw: (_ for _ in ()).throw(AssertionError("LLM must not run")),
    )
    assert unsafe.ok is True
    assert unsafe.plan is not None and unsafe.plan.intent_status == "rejected_unsafe"

    # Non-generic analytical question MUST route to the LLM, not summary fast path.
    called = False

    def _spy_llm(messages, *, model=None):
        nonlocal called
        called = True
        return AIMessage(
            content=json.dumps(
                {
                    "intent_status": "ready",
                    "operation": "group_aggregate",
                    "group_by": ["region"],
                    "aggregations": [{"func": "sum", "column": "revenue", "alias": "total_revenue"}],
                }
            )
        )

    outcome = plan_analytics_query("Summarize revenue by region", parsed.profile, llm_fn=_spy_llm)
    assert called is True
    assert outcome.ok is True
    assert outcome.plan is not None and outcome.plan.operation == "group_aggregate"


def test_live_nemotron_null_optional_defaults_regression() -> None:
    """Reproduces exact live nvidia/nemotron-3.5-lightning-30b-a3b response shape."""
    parsed = ingest_dataset_bytes("sales.csv", _sales_csv())

    def _nemotron_null_fields(messages, *, model=None):
        return AIMessage(
            content=json.dumps(
                {
                    "intent_status": "ready",
                    "operation": "aggregate",
                    "filters": None,
                    "group_by": None,
                    "aggregations": [
                        {"func": "sum", "column": "revenue", "alias": "total_revenue"},
                        {"func": "sum", "column": "profit", "alias": "total_profit"},
                        {"func": "sum", "column": "units_sold", "alias": "total_units_sold"},
                    ],
                    "target_columns": None,
                    "date_column": None,
                    "date_interval": None,
                    "sort_by": None,
                    "limit": 20,
                    "top_n": None,
                    "anomaly_method": None,
                    "anomaly_threshold": None,
                    "chart": {"chart_type": None, "title": None},
                    "include_table": True,
                    "confidence": 0.95,
                    "clarification_question": None,
                    "refusal_reason": None,
                    "reasoning_note": "Sum revenue, profit, and units sold.",
                }
            )
        )

    outcome = plan_analytics_query(
        "Calculate total revenue, profit and units sold.",
        parsed.profile,
        llm_fn=_nemotron_null_fields,
    )
    assert outcome.ok is True
    assert outcome.plan is not None
    assert outcome.plan.operation == "aggregate"
    assert outcome.plan.anomaly_method == "iqr"
    assert outcome.plan.filters == []
    assert outcome.plan.chart.chart_type == "none"

    res = execute_validated_plan(parsed.dataframe, outcome.plan, limits=AnalyticsLimits())
    assert res.ok is True
    assert res.metrics["total_revenue"] == 13280
    assert res.metrics["total_profit"] == 3920
    assert res.metrics["total_units_sold"] == 47


def test_fenced_json_allowed_and_diagnostic_codes_classified_safely(
    caplog: pytest.LogCaptureFixture,
) -> None:
    parsed = ingest_dataset_bytes("sales.csv", _sales_csv())

    # Clean single markdown JSON fence parses cleanly.
    fenced = plan_analytics_query(
        "total revenue",
        parsed.profile,
        llm_fn=lambda m, *, model=None: AIMessage(
            content='```json\n{"intent_status":"ready","operation":"aggregate","aggregations":[{"func":"sum","column":"revenue","alias":"total_revenue"}]}\n```'
        ),
    )
    assert fenced.ok is True and fenced.plan is not None

    # 1. provider_unavailable
    unavail = plan_analytics_query(
        "total revenue",
        parsed.profile,
        llm_fn=lambda m, *, model=None: (_ for _ in ()).throw(RuntimeError("network down")),
        request_id="req-unavail-1",
    )
    assert unavail.ok is False and unavail.error_code == "provider_unavailable"

    # 2. provider_empty_response
    empty = plan_analytics_query(
        "total revenue",
        parsed.profile,
        llm_fn=lambda m, *, model=None: AIMessage(content="   "),
        request_id="req-empty-1",
    )
    assert empty.ok is False and empty.error_code == "provider_empty_response"

    # 3. invalid_json (never leaks raw provider output in logs or message)
    secret_marker = "RAW_PROVIDER_SECRET_TOKEN_12345"
    planner_logger = logging.getLogger("app.agents.analytics_agent.planner")
    prev_disabled = planner_logger.disabled
    planner_logger.disabled = False
    try:
        with caplog.at_level(logging.WARNING, logger="app.agents.analytics_agent.planner"):
            bad_json = plan_analytics_query(
                "total revenue",
                parsed.profile,
                llm_fn=lambda m, *, model=None: AIMessage(content=f"Sorry! {secret_marker}"),
                request_id="req-json-1",
            )
    finally:
        planner_logger.disabled = prev_disabled
    assert bad_json.ok is False and bad_json.error_code == "invalid_json"
    assert secret_marker not in (bad_json.error_message or "")
    assert secret_marker not in caplog.text
    assert "req-json-1" in caplog.text

    # 4. missing required field (operation) -> plan_schema_validation_failed
    missing_op = plan_analytics_query(
        "total revenue",
        parsed.profile,
        llm_fn=lambda m, *, model=None: AIMessage(content='{"intent_status":"ready"}'),
        request_id="req-miss-1",
    )
    assert missing_op.ok is False and missing_op.error_code == "plan_schema_validation_failed"

    # 5. extra field -> plan_schema_validation_failed
    extra = plan_analytics_query(
        "total revenue",
        parsed.profile,
        llm_fn=lambda m, *, model=None: AIMessage(
            content='{"intent_status":"ready","operation":"aggregate","python_code":"eval(1)"}'
        ),
        request_id="req-extra-1",
    )
    assert extra.ok is False and extra.error_code == "plan_schema_validation_failed"

    # 6. unsupported operation -> unsupported_operation
    unsup = plan_analytics_query(
        "run regression",
        parsed.profile,
        llm_fn=lambda m, *, model=None: AIMessage(
            content='{"intent_status":"ready","operation":"train_xgboost"}'
        ),
        request_id="req-unsup-1",
    )
    assert unsup.ok is False and unsup.error_code == "unsupported_operation"

    # 7. invalid non-null anomaly_method -> plan_schema_validation_failed
    bad_lit = plan_analytics_query(
        "find outliers",
        parsed.profile,
        llm_fn=lambda m, *, model=None: AIMessage(
            content='{"intent_status":"ready","operation":"anomaly_detection","anomaly_method":"magic"}'
        ),
    )
    assert bad_lit.ok is False and bad_lit.error_code == "plan_schema_validation_failed"

    # 8. unknown dataset column -> clarification_needed with diagnostic code unknown_column
    unk = plan_analytics_query(
        "total gross margin",
        parsed.profile,
        llm_fn=lambda m, *, model=None: AIMessage(
            content='{"intent_status":"ready","operation":"aggregate","aggregations":[{"func":"sum","column":"gross_margin"}]}'
        ),
    )
    assert unk.ok is True
    assert unk.plan is not None and unk.plan.intent_status == "clarification_needed"
    assert unk.error_code == "unknown_column"


def test_bounded_single_repair_retry_recovers_once_and_caps_attempts() -> None:
    parsed = ingest_dataset_bytes("sales.csv", _sales_csv())
    calls = 0

    def _fail_once_then_succeed(messages, *, model=None):
        nonlocal calls
        calls += 1
        if calls == 1:
            return AIMessage(content='{"intent_status":"ready","operation":"aggregate","bad_key":1}')
        assert "<VALIDATION_ERRORS>" in messages[-1]["content"]
        return AIMessage(
            content=json.dumps(
                {
                    "intent_status": "ready",
                    "operation": "aggregate",
                    "aggregations": [{"func": "sum", "column": "revenue", "alias": "total_revenue"}],
                }
            )
        )

    recovered = plan_analytics_query("total revenue", parsed.profile, llm_fn=_fail_once_then_succeed)
    assert calls == 2
    assert recovered.ok is True and recovered.plan is not None

    # Always-invalid output stops strictly after 2 attempts.
    fail_calls = 0

    def _always_bad(messages, *, model=None):
        nonlocal fail_calls
        fail_calls += 1
        return AIMessage(content="not json")

    failed = plan_analytics_query("total revenue", parsed.profile, llm_fn=_always_bad)
    assert fail_calls == 2
    assert failed.ok is False and failed.error_code == "invalid_json"

def test_planner_repairs_incorrect_filter_and_aggregation_keys() -> None:
    parsed = ingest_dataset_bytes("sales.csv", _sales_csv())
    calls = 0

    def _malformed_then_correct(messages, *, model=None):
        nonlocal calls
        calls += 1

        if calls == 1:
            return AIMessage(
                content=json.dumps(
                    {
                        "intent_status": "ready",
                        "operation": "group_aggregate",
                        "filters": [
                            {
                                "col": "region",
                                "operator": "eq",
                                "val": "North",
                            }
                        ],
                        "group_by": ["region"],
                        "aggregations": [
                            {
                                "op": "sum",
                                "col": "revenue",
                            }
                        ],
                    }
                )
            )

        assert "<VALIDATION_ERRORS>" in messages[-1]["content"]

        return AIMessage(
            content=json.dumps(
                {
                    "intent_status": "ready",
                    "operation": "group_aggregate",
                    "filters": [
                        {
                            "column": "region",
                            "op": "eq",
                            "value": "North",
                        }
                    ],
                    "group_by": ["region"],
                    "aggregations": [
                        {
                            "func": "sum",
                            "column": "revenue",
                            "alias": "total_revenue",
                        }
                    ],
                }
            )
        )

    outcome = plan_analytics_query(
        "Show total revenue for the North region.",
        parsed.profile,
        llm_fn=_malformed_then_correct,
    )

    assert calls == 2
    assert outcome.ok is True
    assert outcome.plan is not None
    assert outcome.plan.filters[0].column == "region"
    assert outcome.plan.filters[0].op == "eq"
    assert outcome.plan.filters[0].value == "North"
    assert outcome.plan.aggregations[0].func == "sum"

def test_filtered_calculation_uses_aggregate_operation() -> None:
    parsed = ingest_dataset_bytes("sales.csv", _sales_csv())

    def _aggregate_response(messages, *, model=None):
        return AIMessage(
            content=json.dumps(
                {
                    "intent_status": "ready",
                    "operation": "aggregate",
                    "filters": [
                        {
                            "column": "region",
                            "op": "eq",
                            "value": "North",
                        }
                    ],
                    "group_by": [],
                    "aggregations": [
                        {
                            "func": "mean",
                            "column": "revenue",
                            "alias": "average_revenue",
                        }
                    ],
                }
            )
        )

    outcome = plan_analytics_query(
        "Calculate the average revenue for the North region.",
        parsed.profile,
        llm_fn=_aggregate_response,
    )

    assert outcome.ok is True
    assert outcome.plan is not None
    assert outcome.plan.operation == "aggregate"
    assert len(outcome.plan.filters) == 1
    assert outcome.plan.filters[0].column == "region"
    assert outcome.plan.filters[0].op == "eq"
    assert outcome.plan.filters[0].value == "North"
    assert len(outcome.plan.aggregations) == 1
    assert outcome.plan.aggregations[0].func == "mean"
    assert outcome.plan.aggregations[0].column == "revenue"