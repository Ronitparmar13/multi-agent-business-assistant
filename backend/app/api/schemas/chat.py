
"""Request schema for the unified chat API."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.agent import MAX_QUERY_LENGTH


class ConversationTurn(BaseModel):
    """One prior chat turn sent as untrusted conversational context."""

    model_config = ConfigDict(extra="forbid")

    role: Literal["user", "assistant"]
    content: str = Field(..., min_length=1, max_length=2000)

    @field_validator("content")
    @classmethod
    def strip_content(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("history content must not be blank")
        return cleaned


class ChatMessageRequest(BaseModel):
    """One user message submitted to the main orchestrator."""

    model_config = ConfigDict(extra="forbid")

    query: str = Field(..., min_length=1, max_length=MAX_QUERY_LENGTH)
    conversation_id: str | None = Field(default=None, min_length=1, max_length=128)
    message_id: str | None = Field(default=None, min_length=1, max_length=128)

    # These are selection references, not proof of authorization.
    # Analytics validates dataset access against the authenticated actor.
    dataset_id: str | None = Field(default=None, min_length=1, max_length=128)
    sheet_name: str | None = Field(default=None, max_length=128)
    history: list[ConversationTurn] = Field(default_factory=list, max_length=12)
    save_lead_on_contact: bool = Field(default=False)

    @field_validator("query")
    @classmethod
    def strip_query(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("query must not be blank")
        return cleaned

    @field_validator("conversation_id", "message_id", "dataset_id", "sheet_name")
    @classmethod
    def strip_optional_values(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None


class ChatThreadUpsertRequest(BaseModel):
    """Persist one authenticated user's chat session into PostgreSQL."""

    model_config = ConfigDict(extra="forbid")

    title: str = Field(..., min_length=1, max_length=200)
    dataset_id: str | None = Field(default=None, max_length=128)
    last_agent: str | None = Field(default=None, max_length=32)
    is_greeting: bool = Field(default=False)
    is_general_chat: bool = Field(default=False)
    handoff_required: bool = Field(default=False)
    updated_at_ms: int = Field(..., ge=0)
    entries: list[dict] = Field(default_factory=list, max_length=100)

    @field_validator("title")
    @classmethod
    def strip_title(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            return "New chat"
        return cleaned[:200]


class ChatThreadResponse(BaseModel):
    """Serialized persisted chat thread owned by the authenticated user."""

    id: str
    title: str
    updatedAt: int
    datasetId: str
    entries: list[dict]
    lastAgent: str | None = None
    isGreeting: bool = False
    isGeneralChat: bool = False
    handoffRequired: bool = False


class ChatThreadListResponse(BaseModel):
    items: list[ChatThreadResponse]
