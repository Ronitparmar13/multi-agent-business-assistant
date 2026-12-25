
import os

from dotenv import load_dotenv
from openai import OpenAI, APIError, AuthenticationError, RateLimitError
from langchain_core.messages import AIMessage


# Load environment variables
load_dotenv()

# NVIDIA Official API Client
client = OpenAI(
    base_url="https://integrate.api.nvidia.com/v1",
    api_key=os.getenv("NVIDIA_API_KEY"),
    timeout=120.0,
    max_retries=2
)

MODEL_NAME = "nvidia/nemotron-3.5-lightning-30b-a3b"


def generate_response(messages):
    """
    Generate a customer-facing response using NVIDIA Nemotron.

    Args:
        messages: List of system, user and assistant messages.

    Returns:
        AIMessage: Final LLM response.
    """

    if not os.getenv("NVIDIA_API_KEY"):
        raise ValueError("NVIDIA_API_KEY is missing from .env file.")

    try:
        response = client.chat.completions.create(
            model=MODEL_NAME,
            messages=messages,
            temperature=0.2,
            max_tokens=1500,
            extra_body={
                "chat_template_kwargs": {
                    "enable_thinking": False
                }
            },
            stream=False
        )

        message = response.choices[0].message

        # Only use final response, never expose reasoning content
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
        )

    except RateLimitError as e:
        raise RuntimeError(
            f"NVIDIA API rate limit exceeded: {e}"
        )

    except APIError as e:
        raise RuntimeError(
            f"NVIDIA API error: {e}"
        )

    except ValueError:
        raise

    except Exception as e:
        raise RuntimeError(
            f"Unexpected LLM error: {e}"
        )


# Standalone LLM Test
if __name__ == "__main__":

    messages = [
        {
            "role": "system",
            "content": (
                "You are NovaTech Electronics customer support assistant. "
                "Provide only clear, concise, customer-facing answers. "
                "Never reveal internal reasoning or analysis."
            )
        },
        {
            "role": "user",
            "content": "Why is my shipment delayed?"
        }
    ]

    try:
        result = generate_response(messages)

        print("\n" + "=" * 55)
        print("NVIDIA NEMOTRON RESPONSE")
        print("=" * 55)
        print(result.content)
        print("=" * 55)

    except Exception as e:
        print(f"\nError: {e}")
