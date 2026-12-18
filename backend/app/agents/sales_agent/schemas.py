"""Internal schemas and field validators for the Sales Agent.

These models are private to the Sales Agent pipeline. Shared request and result
contracts stay in ``app.schemas.agent``.
"""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

LEAD_FIELD_NAMES: tuple[str, ...] = (
    "contact_name",
    "contact_email",
    "contact_phone",
    "company",
    "interest",
    "budget",
    "timeline",
)

LEAD_FIELD_MAX_LENGTHS: dict[str, int] = {
    "contact_name": 255,
    "contact_email": 255,
    "contact_phone": 64,
    "company": 255,
    "interest": 2_000,
    "budget": 128,
    "timeline": 128,
}

SOURCE_MAX_LENGTH = 64

# Conservative email shape: local labels separated by dots, then domain labels
# with at least one dot and an alphabetic top-level label of 2+ characters.
# This checks format only. It does not check whether the mailbox exists.
_EMAIL_PATTERN = re.compile(
    r"^[A-Za-z0-9_%+-]+(?:\.[A-Za-z0-9_%+-]+)*"
    r"@[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
    r"(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*"
    r"\.[A-Za-z]{2,}$"
)

# Phone syntax check only: an optional leading "+" followed by ASCII digits,
# spaces, hyphens, and parentheses. Country-specific rules are not applied.
_PHONE_ALLOWED_PATTERN = re.compile(r"^\+?[0-9()\-\s]+$")
PHONE_MIN_DIGITS = 7
PHONE_MAX_DIGITS = 15


def normalize_whitespace(value: str) -> str:
    """Collapse whitespace runs to one space and strip both ends."""
    return " ".join(value.split())


EMAIL_MAX_LENGTH = 254
EMAIL_LOCAL_PART_MAX_LENGTH = 64


def is_valid_email_format(value: str) -> bool:
    """Return True when ``value`` passes the conservative email format check.

    This is a conservative format check, not a complete RFC email validator.
    """
    if not value or len(value) > EMAIL_MAX_LENGTH:
        return False
    if value.count("@") != 1:
        return False
    local_part, _domain = value.split("@", 1)
    if len(local_part) > EMAIL_LOCAL_PART_MAX_LENGTH:
        return False
    return bool(_EMAIL_PATTERN.fullmatch(value))


def is_valid_phone_syntax(value: str) -> bool:
    """Return True when ``value`` passes the documented phone syntax check.

    Allowed characters: optional leading ``+``, ASCII digits, spaces, hyphens,
    and parentheses. The value must contain 7 to 15 digits. This is a syntax
    check only. It does not claim that the number is valid in any country.
    """
    if not value or not _PHONE_ALLOWED_PATTERN.fullmatch(value):
        return False
    digit_count = sum(1 for char in value if char.isdigit())
    return PHONE_MIN_DIGITS <= digit_count <= PHONE_MAX_DIGITS


class _WhitespaceMixin(BaseModel):
    @field_validator("*", mode="before")
    @classmethod
    def normalize_text_fields(cls, value: object) -> object:
        if value is None:
            return None
        if isinstance(value, str):
            normalized = normalize_whitespace(value)
            return normalized or None
        return value


class LeadFields(_WhitespaceMixin):
    """Normalized, nullable lead fields. Unknown keys are rejected."""

    model_config = ConfigDict(extra="forbid")

    contact_name: str | None = Field(default=None, max_length=255)
    contact_email: str | None = Field(default=None, max_length=255)
    contact_phone: str | None = Field(default=None, max_length=64)
    company: str | None = Field(default=None, max_length=255)
    interest: str | None = Field(default=None, max_length=2_000)
    budget: str | None = Field(default=None, max_length=128)
    timeline: str | None = Field(default=None, max_length=128)


class ExtractedFieldCandidate(BaseModel):
    """One field proposed by the LLM: a value and its supporting quote."""

    model_config = ConfigDict(extra="forbid")

    value: str | None = None
    evidence: str | None = None


class LeadExtractionResponse(_WhitespaceMixin):
    """Strict shape of the JSON object returned by the extraction prompt."""

    model_config = ConfigDict(extra="forbid")

    contact_name: ExtractedFieldCandidate | None = None
    contact_email: ExtractedFieldCandidate | None = None
    contact_phone: ExtractedFieldCandidate | None = None
    company: ExtractedFieldCandidate | None = None
    interest: ExtractedFieldCandidate | None = None
    budget: ExtractedFieldCandidate | None = None
    timeline: ExtractedFieldCandidate | None = None


class LeadExtractionResult(BaseModel):
    """Validated output of the extraction stage. Values stay unconfirmed."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["success", "failed"]
    fields: LeadFields = Field(default_factory=LeadFields)
    evidence: dict[str, str] = Field(default_factory=dict)
    rejected_fields: dict[str, str] = Field(default_factory=dict)
    errors: list[str] = Field(default_factory=list)
    unconfirmed: Literal[True] = True
