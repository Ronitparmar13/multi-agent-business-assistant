from langgraph.graph import StateGraph, START, END

from state import SupportState
from routing import classify_query
from nodes import retrieve_node, generate_node, handoff_node


def route_query(state):
    if state["route"] == "retrieve":
        return "retrieve"

    return "handoff"


builder = StateGraph(SupportState)

builder.add_node("classify", classify_query)
builder.add_node("retrieve", retrieve_node)
builder.add_node("generate", generate_node)
builder.add_node("handoff", handoff_node)

builder.add_edge(START, "classify")

builder.add_conditional_edges(
    "classify",
    route_query,
    {
        "retrieve": "retrieve",
        "handoff": "handoff"
    }
)

builder.add_edge("retrieve", "generate")
builder.add_edge("generate", END)
builder.add_edge("handoff", END)

support_graph = builder.compile()