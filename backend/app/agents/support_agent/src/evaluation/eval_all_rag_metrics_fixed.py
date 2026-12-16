
import json
import re
import sys
from pathlib import Path

from dotenv import load_dotenv
from langsmith import Client


# --------------------------------------------------
# 1. PROJECT CONFIGURATION
# --------------------------------------------------

ROOT_DIR = Path(__file__).resolve().parents[1]

DATASET_PATH = (
    ROOT_DIR / "evaluation" / "datasets" / "support_eval_dataset.json"
)

SUPPORT_SRC = ROOT_DIR
sys.path.insert(0, str(SUPPORT_SRC))

load_dotenv(ROOT_DIR / ".env")

from graph import support_graph
from llm import generate_response


DATASET_NAME = "Support Agentic RAG Evaluation with 50 Q&A "


# --------------------------------------------------
# 2. LOAD DATASET
# --------------------------------------------------

with open(DATASET_PATH, "r", encoding="utf-8") as file:
    examples = json.load(file)

client = Client()


def create_langsmith_dataset():
    if client.has_dataset(dataset_name=DATASET_NAME):
        dataset = client.read_dataset(dataset_name=DATASET_NAME)
        print(f"Dataset already exists: {dataset.name}")
        return dataset

    dataset = client.create_dataset(
        dataset_name=DATASET_NAME,
        description="50 custom test cases Support RAG Agent"
    )

    for item in examples:
        client.create_example(
            inputs=item["inputs"],
            outputs=item["outputs"],
            metadata=item.get("metadata", {}),
            dataset_id=dataset.id
        )

    print(f"Created dataset: {dataset.name}")
    return dataset


# --------------------------------------------------
# 3. RUN SUPPORT AGENT
# --------------------------------------------------

def run_support_agent(inputs: dict) -> dict:

    question = inputs["question"]

    result = support_graph.invoke({
        "query": question,
        "intent": "unknown",
        "route": "fallback",
        "context": "",
        "sources": [],
        "answer": "",
        "retry_count": 0
    })

    return {
        "question": question,
        "answer": result.get("answer", ""),
        "intent": result.get("intent", "unknown"),
        "route": result.get("route", "fallback"),
        "sources": result.get("sources", []),
        "context": result.get("context", "")
    }


# --------------------------------------------------
# 4. ROUTING EVALUATOR
# --------------------------------------------------

def routing_evaluator(
    outputs: dict,
    reference_outputs: dict
) -> dict:

    expected_intent = reference_outputs["expected_intent"]
    expected_route = reference_outputs["expected_route"]

    # Current Support graph hands off unknown queries.
    if expected_intent == "unknown":
        expected_route = "handoff"

    intent_correct = outputs["intent"] == expected_intent
    route_correct = outputs["route"] == expected_route

    return {
        "key": "routing_accuracy",
        "score": float(intent_correct and route_correct)
    }


# --------------------------------------------------
# 5. SOURCE EVALUATOR
# --------------------------------------------------

def source_evaluator(
    outputs: dict,
    reference_outputs: dict
) -> dict:

    expected_source = reference_outputs.get("expected_source", "")
    actual_sources = outputs.get("sources", [])

    if reference_outputs["expected_intent"] != "support":
        score = float(len(actual_sources) == 0)

    else:
        score = float(
            any(
                expected_source in source.get("source", "")
                for source in actual_sources
            )
        )

    return {
        "key": "source_accuracy",
        "score": score
    }


# --------------------------------------------------
# 6. JSON PARSER FOR LLM JUDGE
# --------------------------------------------------

def parse_judge_json(response_text: str) -> dict:

    if not response_text:
        raise ValueError("LLM judge returned empty content.")

    # Extract JSON if the model wraps it in extra text.
    match = re.search(r"\{.*\}", response_text, re.DOTALL)

    if not match:
        raise ValueError("Could not find JSON in judge response.")

    return json.loads(match.group(0))



# LLM-AS-A-JUDGE

def quality_evaluator(
    outputs: dict,
    reference_outputs: dict
):
    """
    Scores answer correctness, retrieval relevance, context relevance,
    and faithfulness for support-document questions.
    """

    metric_names = [
        "answer_correctness",
        "retrieval_relevance",
        "context_relevance",
        "faithfulness"
    ]

    # These four metrics are not applicable to sales/analytics/unknown routes.
    # Return explicit null-score results instead of an invalid empty list.
    if reference_outputs["expected_intent"] != "support":
        # Return one explicit N/A result (never an empty list).
        # The four RAG metrics are emitted only for support queries, so
        # their averages are calculated from applicable support examples.
        return [{
            "key": "rag_quality_not_applicable",
            "score": 1.0,
            "comment": "N/A: this is not a support-document query; excluded from the four RAG quality metrics."
        }]

    question = outputs.get("question", "")
    answer = outputs.get("answer", "")
    context = outputs.get("context", "")
    expected_answer = reference_outputs.get("expected_answer", "")

    if not answer.strip() or not context.strip():
        return [
                    {
                        "key": metric,
                        "score": 0.0,
                        "comment": "No generated answer or retrieved context was available."
                    }
                    for metric in metric_names
                ]

    messages = [
        {
            "role": "system",
            "content": """
You are an independent evaluator for a Retrieval-Augmented Generation
(RAG) customer support system.

Evaluate the answer and retrieval using ONLY the customer question,
reference answer, retrieved context, and generated answer.

Return ONLY valid JSON with exactly these numeric fields:
{
  "answer_correctness": 0.0,
  "retrieval_relevance": 0.0,
  "context_relevance": 0.0,
  "faithfulness": 0.0
}

Score every metric from 0.0 to 1.0.

1. answer_correctness:
Compare the generated answer with the reference answer.
Accept semantically equivalent wording. Penalize missing important facts,
incorrect claims, and contradictions.

2. retrieval_relevance:
Judge whether the retrieved documents/chunks are relevant to the customer's
question. Score highly when the retrieved material directly addresses the
question; penalize unrelated or off-topic retrieved material.

3. context_relevance:
Judge whether the retrieved context contains sufficient, useful information
to answer the question. Penalize context that is mostly irrelevant, incomplete,
or does not contain the facts needed for the answer.
This is about the usefulness and sufficiency of the full context, not merely
whether one retrieved chunk mentions a matching keyword.

4. faithfulness:
Check whether every factual claim in the generated answer is supported by
the retrieved context. Penalize unsupported claims and hallucinations.

Do not use outside knowledge. Do not reward confident-sounding answers.
Keep retrieval_relevance and context_relevance conceptually distinct.
"""
        },
        {
            "role": "user",
            "content": f"""
CUSTOMER QUESTION:
{question}

REFERENCE ANSWER:
{expected_answer}

RETRIEVED CONTEXT:
{context[:10000]}

GENERATED ANSWER:
{answer}

Evaluate all four metrics.
"""
        }
    ]

    judge_response = generate_response(messages)
    scores = parse_judge_json(judge_response.content)

    results = []
    for metric in metric_names:
        score = float(scores[metric])
        if not 0.0 <= score <= 1.0:
            raise ValueError(f"Invalid score for {metric}: {score}")

        results.append({
            "key": metric,
            "score": score
        })

    return results



#  RUN EVALUATION

def main():

    print("Checking LangSmith dataset...")
    dataset = create_langsmith_dataset()

    print("\nStarting full Support RAG evaluation...")
    print("Metrics:")
    print("- Routing Accuracy")
    print("- Source Accuracy")
    print("- Answer Correctness")
    print("- Retrieval Relevance")
    print("- Context Relevance")
    print("- Faithfulness / Groundedness")

    results = client.evaluate(
        run_support_agent,
        data=dataset.id,
        evaluators=[
            routing_evaluator,
            source_evaluator,
            quality_evaluator
        ],
        experiment_prefix="support-rag-full-evaluation",
        description=(
            "Full evaluation of NovaTech Support RAG Agent "
            "using 50 custom examples and NVIDIA LLM-as-a-Judge"
        ),
        max_concurrency=1
    )

    print("\nEvaluation completed successfully.")
    print("Experiment:", results.experiment_name)


if __name__ == "__main__":
    main()
