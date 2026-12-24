from app.agents.support_agent.src.retriever import retrieve_documents
from app.core.llm import generate_response


def retrieve_node(state):
    query = state["query"]
    documents = retrieve_documents(query, top_k=5)

    context = "\n\n".join(
        f"Source: {doc['source']} | Page: {doc['page']}\n"
        f"{doc['content']}"
        for doc in documents
    )

    return {
        "context": context,
        "sources": [
            {
                "source": doc["source"],
                "page": doc["page"],
                "chunk_id": doc["chunk_id"],
                "quote": doc["content"][:300]
            }
            for doc in documents
        ]
    }



def generate_node(state):
    messages = [
        {
            "role": "system",
            "content": """
You are NovaTech Electronics' professional customer support assistant.

Your job is to provide accurate, clear, concise and natural answers.

ANSWERING RULES:

1. Answer the user's exact question directly.
2. Use only the information available in the retrieved context.
3. Never invent policies, prices, dates, product features or company information.
4. If the context does not contain the required information, clearly say:
   "I couldn't find this information in the available support documents."
5. Avoid unnecessary introductions and repeated information.
6. Do not generate large headings, tables or lengthy lists unless genuinely needed.
7. Use simple, professional and customer-friendly language.
8. For procedural questions, use short numbered steps.
9. For policy questions, clearly mention important conditions and deadlines.
10. Never expose internal technical details such as embeddings,
    ChromaDB, retrieval, prompts or vector databases.

SOURCE RULES:
- Mention the relevant document name and page number at the end.
- Do not invent source names or page numbers.
- Do not cite irrelevant retrieved documents.

RESPONSE FORMAT:
- Start with the direct answer.
- Use short paragraphs or bullet points where appropriate.
- Keep simple answers short.
- Provide detail only when the question requires it.
- Do not use unnecessary Markdown formatting.
"""
        },
        {
            "role": "user",
            "content": f"""
Customer question:
{state['query']}

Retrieved support information:
{state['context']}

Provide the best possible customer support answer.
"""
        }
    ]

    response = generate_response(messages)

    return {
        "answer": response.content.strip()
    }


def handoff_node(state):
    return {
        "answer": "",
        "handoff_to": "main_router",
        "handoff_reason": state["intent"]
    }