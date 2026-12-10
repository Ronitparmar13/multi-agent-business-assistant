
import json

from llm import generate_response


def classify_query(state):
    query = state["query"]

    messages = [
        {
            "role": "system",
            "content": """
You are an intent classifier for a multi-agent business assistant.

Classify the customer query into exactly one category:

support:
Company profile, FAQs, product information, shipping policy,
returns, refunds, cancellation, troubleshooting and support documents.

sales:
Lead management, customer acquisition, sales enquiries,
lead conversion and sales-related activities.

analytics:
Revenue, sales reports, business performance, trends,
statistics and database analytics.

unknown:
Queries unrelated to the business assistant.

Return only valid JSON:
{"intent": "support"}
or the corresponding category.
"""
        },
        {
            "role": "user",
            "content": query
        }
    ]

    response = generate_response(messages)

    try:
        result = json.loads(response.content)
        intent = result.get("intent", "unknown")
    except (json.JSONDecodeError, AttributeError):
        intent = "unknown"

    if intent not in {"support", "sales", "analytics", "unknown"}:
        intent = "unknown"

    route = "retrieve" if intent == "support" else "handoff"

    return {
        "intent": intent,
        "route": route
    }
