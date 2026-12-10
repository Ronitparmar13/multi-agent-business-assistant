
from graph import support_graph


def run_agent(query):
    result = support_graph.invoke({
        "query": query,
        "intent": "unknown",
        "route": "fallback",
        "context": "",
        "sources": [],
        "answer": "",
        "retry_count": 0
    })

    print("\n" + "-" * 60)
    print(f"Intent : {result['intent']}")
    print(f"Route  : {result['route']}")

    if result["route"] == "retrieve":
        print(f"\nAssistant:\n{result['answer']}")

        if result.get("sources"):
            print("\nSources:")
            for source in result["sources"]:
                print(f"- {source['source']} (Page {source['page']})")

    else:
        print("\nHandoff to:", result.get("handoff_to"))
        print("Reason:", result.get("handoff_reason"))

    print("-" * 60)


def main():
    print("=" * 60)
    print("  ----------------SUPPORT ASSISTANT-----------------")
    print("=" * 60)
    print("Ask anything or type 'exit' to quit.\n")

    while True:
        try:
            query = input("You: ").strip()

            if query.lower() in {"exit", "quit", "bye"}:
                print("\nAssistant: Goodbye!")
                break

            if not query:
                continue

            run_agent(query)

        except KeyboardInterrupt:
            print("\n\nAssistant: Session ended.")
            break

        except Exception as error:
            print(f"\nError: {error}")


if __name__ == "__main__":
    main()
