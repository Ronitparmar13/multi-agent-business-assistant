"""Sales Agent entry point for Slice 1.

Extracts unconfirmed lead fields from the user query and scores data
completeness. This module does not write to the database, send email, or hand
off to another agent.
"""

from __future__ import annotations

from typing import Any

from app.agents.sales_agent.extraction import extract_lead
from app.agents.sales_agent.scoring import (
    LeadDataCompletenessResult,
    score_lead_data_completeness,
)
from app.agents.sales_agent.schemas import (
    LEAD_FIELD_NAMES,
    LeadExtractionResult,
)
from app.core.constants import AgentName
from app.schemas.agent import AgentRequest, AgentResult


def _build_sales_metadata(
    extraction: LeadExtractionResult,
    completeness: LeadDataCompletenessResult,
) -> dict[str, Any]:
    return {
        "extraction_status": extraction.status,
        "unconfirmed": True,
        "fields": {
            name: getattr(extraction.fields, name) for name in LEAD_FIELD_NAMES
        },
        "evidence": dict(extraction.evidence),
        "rejected_fields": dict(extraction.rejected_fields),
        "errors": list(extraction.errors),
        "lead_data_completeness_score": completeness.lead_data_completeness_score,
        "completeness_breakdown": dict(completeness.breakdown),
        "rubric_version": completeness.rubric_version,
        "missing_fields": list(completeness.missing_fields),
        "invalid_fields": list(completeness.invalid_fields),
    }


def _has_accepted_fields(extraction: LeadExtractionResult) -> bool:
    return any(
        getattr(extraction.fields, name) is not None for name in LEAD_FIELD_NAMES
    )


def _build_answer(
    extraction: LeadExtractionResult,
    completeness: LeadDataCompletenessResult,
) -> str:
    if extraction.status == "failed":
        return "Lead extraction failed."
    if not _has_accepted_fields(extraction):
        return (
            "No usable lead details were found. "
            "Please share relevant lead information such as name, email, "
            "phone, company, interest, budget, or timeline."
        )
    score = f"{completeness.lead_data_completeness_score:g}"
    return (
        "Extracted unconfirmed lead fields. "
        f"Lead data completeness score: {score}/100."
    )


async def run_agent(request: AgentRequest) -> AgentResult:
    """Extract lead fields for a validated request and return the shared result."""
    extraction = await extract_lead(request.query)
    completeness = score_lead_data_completeness(extraction.fields)

    return AgentResult(
        selected_agent=AgentName.SALES,
        answer=_build_answer(extraction, completeness),
        confidence=0.0,
        citations=[],
        handoff_required=False,
        metadata={"sales": _build_sales_metadata(extraction, completeness)},
    )
