"""Shared configuration, constants, and NVIDIA LLM client."""

from app.core.config import Settings, get_settings
from app.core.llm import generate_response, get_nvidia_client

__all__ = [
    "Settings",
    "get_settings",
    "generate_response",
    "get_nvidia_client",
]
