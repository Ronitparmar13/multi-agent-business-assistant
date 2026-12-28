"""Main Router classifier for the Multi-Agent AI Business Assistant."""

from __future__ import annotations

import asyncio
import json
import logging
import re
from typing import Any

from pydantic import ValidationError

from app.core.constants import AgentName
from app.core.llm import generate_response
from app.orchestrator.prompts.router import (
    ROUTER_PROMPT_VERSION,
    ROUTER_SYSTEM_PROMPT,
)
from app.schemas.agent import AgentRequest
from app.schemas.routing import RoutingDecision

logger = logging.getLogger(__name__)

_DELIMITER_TAG_RE = re.compile(
    r"</?\s*(?:TRUSTED_ROUTING_CONTEXT|USER_MESSAGE|SYSTEM)\s*>",
    re.IGNORECASE,
)
_FENCED_JSON_RE = re.compile(r"^```(?:json)?\s*(\{.*\})\s*```$", re.DOTALL | re.I)
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_MAX_REASON_LENGTH = 240


def _unknown_decision(reason: str) -> RoutingDecision:
    """Return a safe clarification/handoff decision."""
    return RoutingDecision(
        selected_agent=AgentName.UNKNOWN,
        confidence=0.0,
        handoff_required=True,
        reason=reason,
    )


def _reject_json_constant(token: str) -> Any:
    raise ValueError(f"Non-standard JSON constant not allowed: {token}")


def _extract_json_object(raw_output: str) -> dict[str, Any]:
    cleaned = raw_output.strip()
    if not cleaned:
        raise ValueError("Empty router output.")

    fenced = _FENCED_JSON_RE.match(cleaned)
    if fenced:
        cleaned = fenced.group(1).strip()

    if not (cleaned.startswith("{") and cleaned.endswith("}")):
        raise ValueError("Router output was not a single JSON object.")

    parsed = json.loads(cleaned, parse_constant=_reject_json_constant)
    if not isinstance(parsed, dict):
        raise ValueError("Router output root must be a JSON object.")
    return parsed


def _sanitize_reason(reason: str | None) -> str | None:
    if reason is None:
        return None
    cleaned = _CONTROL_CHARS_RE.sub("", reason).strip()
    if not cleaned:
        return None
    return cleaned[:_MAX_REASON_LENGTH]


def _sanitize_untrusted_query(query: str) -> str:
    return _DELIMITER_TAG_RE.sub("", query)


def _validate_routing_payload(parsed_output: dict[str, Any]) -> RoutingDecision:
    """Strictly validate raw JSON types before constructing ``RoutingDecision``."""
    raw_confidence = parsed_output.get("confidence")
    # In Python isinstance(True, int) is True; reject booleans and non-numbers explicitly.
    if isinstance(raw_confidence, bool) or not isinstance(
        raw_confidence, (int, float)
    ):
        raise ValueError("confidence must be a finite number.")

    if "handoff_required" in parsed_output and not isinstance(
        parsed_output["handoff_required"], bool
    ):
        raise ValueError("handoff_required must be a boolean.")

    decision = RoutingDecision.model_validate(parsed_output)
    return decision.model_copy(
        update={"reason": _sanitize_reason(decision.reason)}
    )


async def route_request(request: AgentRequest) -> RoutingDecision:
    """
    Classify a validated request into one supported specialist or unknown.

    This function only classifies. It does not execute specialist agents,
    perform database operations, or create customer-facing answers.
    """
    # Determine dataset availability strictly from trusted request metadata.
    # Never infer dataset IDs from natural-language text in request.query.
    dataset_id = request.metadata.get("dataset_id")
    dataset_available = isinstance(dataset_id, str) and bool(dataset_id.strip())

    # Dataset presence is a routing hint only; Analytics enforces authorization.
    routing_context = {
        "dataset_available": dataset_available,
    }
    safe_query = _sanitize_untrusted_query(request.query)

    messages = [
        {
            "role": "system",
            "content": ROUTER_SYSTEM_PROMPT,
        },
        {
            "role": "user",
            "content": (
                "<TRUSTED_ROUTING_CONTEXT>\n"
                f"{json.dumps(routing_context, ensure_ascii=True)}\n"
                "</TRUSTED_ROUTING_CONTEXT>\n\n"
                "<USER_MESSAGE>\n"
                f"{safe_query}\n"
                "</USER_MESSAGE>\n\n"
                "Return ONLY the JSON RoutingDecision object."
            ),
        },
    ]

    try:
        response = await asyncio.to_thread(generate_response, messages)
        raw_output = response.content

        if not isinstance(raw_output, str) or not raw_output.strip():
            logger.warning(
                "Router returned empty output. prompt_version=%s",
                ROUTER_PROMPT_VERSION,
            )
            return _unknown_decision(
                "The router returned an empty classification."
            )

        # Require valid JSON object; never execute or interpret generated code.
        parsed_output = _extract_json_object(raw_output)
        decision = _validate_routing_payload(parsed_output)

    except (json.JSONDecodeError, ValidationError, ValueError) as exc:
        logger.warning(
            "Router classification validation failed error_type=%s prompt_version=%s",
            type(exc).__name__,
            ROUTER_PROMPT_VERSION,
        )
        return _unknown_decision(
            "The request could not be classified reliably. Please clarify."
        )

    except Exception as exc:
        logger.warning(
            "Router classification service failed error_type=%s prompt_version=%s",
            type(exc).__name__,
            ROUTER_PROMPT_VERSION,
        )
        return _unknown_decision(
            "The routing service is temporarily unavailable. Please retry."
        )

    # Never route an Analytics request without a trusted selected dataset.
    if (
        decision.selected_agent == AgentName.ANALYTICS
        and not dataset_available
    ):
        return _unknown_decision(
            "Please upload or select a dataset before requesting analytics."
        )

    # Unknown always requires clarification or escalation.
    if decision.selected_agent == AgentName.UNKNOWN:
        return decision.model_copy(
            update={
                "handoff_required": True,
                "reason": decision.reason or "The request needs clarification.",
            }
        )

    return decision
