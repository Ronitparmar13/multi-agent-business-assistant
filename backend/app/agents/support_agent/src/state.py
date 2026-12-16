
from typing import TypedDict, Literal


class SupportState(TypedDict):
    query: str
    intent: Literal["support", "sales", "analytics", "unknown"]
    route: Literal["retrieve", "handoff", "fallback"]
    context: str
    sources: list
    answer: str
    retry_count: int
    handoff_to: str
    handoff_reason: str
