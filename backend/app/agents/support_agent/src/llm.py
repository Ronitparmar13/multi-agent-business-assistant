
import os

from dotenv import load_dotenv
from openai import OpenAI
from langchain_core.messages import AIMessage

load_dotenv()

client = OpenAI(
    base_url=os.getenv("FREELLMAPI_BASE_URL"),
    api_key=os.getenv("FREELLMAPI_API_KEY")
)


def generate_response(messages):
    response = client.chat.completions.create(
        model=os.getenv("FREELLMAPI_MODEL", "auto"),
        messages=messages,
        temperature=0.2,
        max_tokens=1000
    )

    return AIMessage(
        content=response.choices[0].message.content
    )


if __name__ == "__main__":
    messages = [
        {
            "role": "system",
            "content": "You are NovaTech Electronics customer support assistant."
        },
        {
            "role": "user",
            "content": "Why is my shipment delayed?"
        }
    ]

    result = generate_response(messages)
    print(result.content)
