
"""Request schema for the unified chat API."""

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.agent import MAX_QUERY_LENGTH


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
