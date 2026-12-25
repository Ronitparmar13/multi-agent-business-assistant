
import chromadb

from functools import lru_cache
from pathlib import Path
from chromadb.utils.embedding_functions import SentenceTransformerEmbeddingFunction


BASE_DIR = Path(__file__).resolve().parent.parent
CHROMA_DIR = BASE_DIR / "chroma_db"

COLLECTION_NAME = "novatech_support"
EMBEDDING_MODEL = "sentence-transformers/all-MiniLM-L6-v2"

client = chromadb.PersistentClient(path=str(CHROMA_DIR))


@lru_cache(maxsize=1)
def get_support_collection():
    """Load the existing Support collection only when retrieval is requested."""
    embedding_function = SentenceTransformerEmbeddingFunction(
        model_name=EMBEDDING_MODEL
    )

    return client.get_collection(
        name=COLLECTION_NAME,
        embedding_function=embedding_function
    )


def retrieve_documents(query: str, top_k: int = 5) -> list:
    if not query.strip():
        raise ValueError("Query cannot be empty.")

    collection = get_support_collection()

    count = collection.count()
    if count == 0:
        return []

    results = collection.query(
        query_texts=[query],
        n_results=min(top_k, count),
        include=["documents", "metadatas", "distances"]
    )

    retrieved_documents = []

    for chunk_id, document, metadata, distance in zip(
        results["ids"][0],
        results["documents"][0],
        results["metadatas"][0],
        results["distances"][0]
    ):
        retrieved_documents.append({
            "chunk_id": chunk_id,
            "content": document,
            "source": metadata["source"],
            "page": metadata["page"],
            "distance": distance
        })

    return retrieved_documents


if __name__ == "__main__":
    query = input("Enter customer query: ")

    results = retrieve_documents(query)

    for index, result in enumerate(results, start=1):
        print(f"\nResult {index}")
        print(f"Source: {result['source']}")
        print(f"Page: {result['page']}")
        print(f"Distance: {result['distance']:.4f}")
        print(f"Content: {result['content']}")
