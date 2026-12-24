"""Shared configuration, constants, and NVIDIA LLM client.

Exports are loaded lazily to avoid importing the LLM client when
only configuration settings are required.
"""

from importlib import import_module
from typing import Any


_EXPORTS = {
    "Settings": "config",
    "get_settings": "config",
    "generate_response": "llm",
    "get_nvidia_client": "llm",
}

__all__ = list(_EXPORTS)


def __getattr__(name: str) -> Any:
    """Load a shared core export only when requested."""
    module_name = _EXPORTS.get(name)

    if module_name is None:
        raise AttributeError(
            f"module {__name__!r} has no attribute {name!r}"
        )

    module = import_module(f".{module_name}", __name__)
    value = getattr(module, name)

    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(__all__))