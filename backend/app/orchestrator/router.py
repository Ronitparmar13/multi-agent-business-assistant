
"""Main Router classifier for the Multi-Agent AI Business Assistant."""

import json
import logging

from pydantic import ValidationError

from app.core.constants import AgentName
from app.core.llm import generate_response
from app.schemas.agent import AgentRequest
from app.schemas.routing import RoutingDecision
from app.orchestrator.prompts.router import (
    ROUTER_PROMPT_VERSION,
    ROUTER_SYSTEM_PROMPT,
)

logger = logging.getLogger(__name__)


def _unknown_decision(reason: str) -> RoutingDecision:
    """Return a safe clarification decision."""
    return RoutingDecision(
        selected_agent=AgentName.UNKNOWN,
        confidence=0.0,
        handoff_required=True,
        reason=reason,
    )


async def route_request(request: AgentRequest) -> RoutingDecision:
    """
    Classify a validated request into one supported specialist or unknown.

    This function only classifies. It does not execute specialist agents,
    perform database operations, or create customer-facing answers.
    """

    # Determine dataset availability from trusted request metadata.
    dataset_id = request.metadata.get("dataset_id")
    dataset_available = isinstance(dataset_id, str) and bool(dataset_id.strip())

    # Dataset presence is a routing hint only.
    # Analytics authorization is enforced by the Analytics specialist.
    routing_context = {
        "dataset_available": dataset_available,
    }

    messages = [
        {
            "role": "system",
            "content": ROUTER_SYSTEM_PROMPT,
        },
        {
            "role": "user",
            "content": (
                "Trusted routing context:\n"
                f"{json.dumps(routing_context)}\n\n"
                "Classify this user request:\n"
                f"{request.query}"
            ),
        },
    ]

    try:
        response = generate_response(messages)
        raw_output = response.content

        if not isinstance(raw_output, str) or not raw_output.strip():
            return _unknown_decision(
                "The router returned an empty classification."
            )

        # Require valid JSON. Do not execute or interpret generated code.
        parsed_output = json.loads(raw_output)

        if not isinstance(parsed_output, dict):
            return _unknown_decision(
                "The router returned an invalid response format."
            )

        decision = RoutingDecision.model_validate(parsed_output)

    except (json.JSONDecodeError, ValidationError, ValueError):
        logger.warning(
            "Router classification validation failed. Prompt version: %s",
            ROUTER_PROMPT_VERSION,
        )
        return _unknown_decision(
            "The request could not be classified reliably. Please clarify."
        )

    except Exception:
        logger.exception(
            "Router classification service failed. Prompt version: %s",
            ROUTER_PROMPT_VERSION,
        )
        return _unknown_decision(
            "The routing service is temporarily unavailable. Please retry."
        )

    # Never send an Analytics request without a selected dataset.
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
            update={"handoff_required": True}
        )

    return decision
