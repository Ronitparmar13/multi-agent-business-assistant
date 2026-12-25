"""Shared NVIDIA OpenAI-compatible client.

Interface matches Support RAG ``generate_response(messages) -> AIMessage`` so
Kayden's agent can switch imports in a later coordinated PR without a
signature change. Do not add a second LLM client in specialist packages.
"""

from __future__ import annotations

from typing import Any

from langchain_core.messages import AIMessage
from openai import APIError, AuthenticationError, OpenAI, RateLimitError

from app.core.config import get_settings

_client: OpenAI | None = None


def get_nvidia_client() -> OpenAI:
    """Return a process-wide NVIDIA client. Does not construct a second SDK type."""
    global _client
    if _client is None:
        settings = get_settings()
        api_key = settings.require_nvidia_api_key()
        _client = OpenAI(
            base_url=settings.nvidia_base_url,
            api_key=api_key,
            timeout=settings.nvidia_timeout,
            max_retries=settings.nvidia_max_retries,
        )
    return _client


def reset_nvidia_client() -> None:
    """Test helper."""
    global _client
    _client = None


def generate_response(
    messages: list[dict[str, Any]],
    *,
    model: str | None = None,
) -> AIMessage:
    """Generate a chat completion using the configured NVIDIA model.

    Args:
        messages: OpenAI-style system/user/assistant dicts.
        model: Optional model override reusing the same shared NVIDIA client.
            Defaults to ``settings.nvidia_model`` when omitted.

    Returns:
        AIMessage with the model’s user-visible content only.
    """
    settings = get_settings()
    settings.require_nvidia_api_key()
    client = get_nvidia_client()
    target_model = (model or "").strip() or settings.nvidia_model

    try:
        response = client.chat.completions.create(
            model=target_model,
            messages=messages,
            temperature=settings.nvidia_temperature,
            max_tokens=settings.nvidia_max_tokens,
            extra_body={
                "chat_template_kwargs": {
                    "enable_thinking": settings.nvidia_enable_thinking,
                }
            },
            stream=False,
        )

        message = response.choices[0].message
        content = message.content

        if not content or not content.strip():
            raise ValueError(
                "NVIDIA model returned empty final content. "
                "Reasoning content will not be exposed."
            )

        return AIMessage(content=content.strip())

    except AuthenticationError:
        raise RuntimeError(
            "NVIDIA API authentication failed. Check NVIDIA_API_KEY."
        ) from None

    except RateLimitError as exc:
        raise RuntimeError(f"NVIDIA API rate limit exceeded: {exc}") from exc

    except APIError as exc:
        raise RuntimeError(f"NVIDIA API error: {exc}") from exc

    except ValueError:
        raise

    except Exception as exc:
        raise RuntimeError(f"Unexpected LLM error: {exc}") from exc
