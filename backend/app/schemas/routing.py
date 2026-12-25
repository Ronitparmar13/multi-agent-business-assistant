"""Canonical router output. Defined once; imported by the orchestrator."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.core.constants import AgentName

SelectedAgent = Literal["support", "sales", "analytics", "unknown"]


class RoutingDecision(BaseModel):
    """Classification and dispatch decision from the main router."""

    model_config = ConfigDict(extra="forbid")

    selected_agent: SelectedAgent
    confidence: float = Field(..., ge=0.0, le=1.0)
    handoff_required: bool = Field(default=False)
    reason: str | None = Field(default=None)

    @field_validator("selected_agent")
    @classmethod
    def selected_agent_allowed(cls, value: str) -> str:
        allowed = {
            AgentName.SUPPORT,
            AgentName.SALES,
            AgentName.ANALYTICS,
            AgentName.UNKNOWN,
        }
        if value not in allowed:
            raise ValueError(f"selected_agent must be one of {sorted(allowed)}")
        return value
