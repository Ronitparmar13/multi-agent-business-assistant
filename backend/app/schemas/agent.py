"""Canonical agent request/result schemas.

Every specialist must accept ``AgentRequest`` and return ``AgentResult``.
Do not copy these models into agent folders.
"""

from __future__ import annotations

from typing import Any

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

from app.schemas.routing import SelectedAgent

MAX_QUERY_LENGTH = 10_000


class Citation(BaseModel):
    """Grounding reference for a retrieved passage."""

    model_config = ConfigDict(extra="forbid")

    source: str = Field(..., min_length=1, description="Document filename or identifier.")
    page: int | None = Field(default=None, ge=1, description="1-based page number when known.")
    chunk_id: str | None = Field(default=None, description="Optional chunk identifier.")
    quote: str | None = Field(default=None, description="Optional supporting excerpt.")

    @field_validator("source")
    @classmethod
    def source_not_blank(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("source must not be blank")
        return stripped


class AgentRequest(BaseModel):
    """Common specialist input."""

    model_config = ConfigDict(extra="forbid")

    query: str = Field(
        ...,
        min_length=1,
        max_length=MAX_QUERY_LENGTH,
        description="Natural-language user input.",
    )
    user_id: str = Field(..., min_length=1)
    workspace_id: str = Field(..., min_length=1)
    conversation_id: str = Field(..., min_length=1)
    message_id: str | None = Field(default=None)
    selected_agent: str | None = Field(
        default=None,
        description="Optional pre-selected specialist; router fills this when known.",
    )
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("query", "user_id", "workspace_id", "conversation_id")
    @classmethod
    def required_strings_stripped(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("field must not be blank")
        return stripped


class AgentResult(BaseModel):
    """Common specialist output."""

    model_config = ConfigDict(extra="forbid")

    answer: str = Field(default="", description="Customer-facing text. Empty when handing off.")
    selected_agent: SelectedAgent = Field(
        ...,
        description="Specialist that produced this result. Same names as RoutingDecision.",
    )
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    citations: list[Citation] = Field(default_factory=list)
    handoff_required: bool = Field(default=False)
    handoff_to: str | None = Field(
        default=None,
        description="Target specialist or 'main_router' when handoff_required is true.",
    )
    handoff_reason: str | None = Field(default=None)
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("handoff_to")
    @classmethod
    def handoff_to_stripped(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        return stripped or None

    @model_validator(mode="after")
    def handoff_requires_target(self) -> "AgentResult":
        if self.handoff_required and not self.handoff_to:
            raise ValueError("handoff_to is required when handoff_required is true")
        return self
