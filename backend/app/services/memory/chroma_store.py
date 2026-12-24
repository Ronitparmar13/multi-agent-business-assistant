
"""ChromaDB vector store for shared long-term business assistant memory."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any

import chromadb
from chromadb.api.models.Collection import Collection
from chromadb.utils.embedding_functions import SentenceTransformerEmbeddingFunction

from app.core.config import get_settings


class MemoryChromaStore:
    """Workspace-scoped vector storage for long-term memories.

    This store uses a dedicated ChromaDB directory and collection.
    It does not access the Support RAG database.
    """

    def __init__(self) -> None:
        self._client: Any | None = None
        self._collection: Collection | None = None
        self._embedding_function: (
            SentenceTransformerEmbeddingFunction | None
        ) = None

    def _initialize(self) -> None:
        """Initialize ChromaDB and the embedding model only when needed."""
        if self._collection is not None:
            return

        settings = get_settings()

        if not settings.memory_enabled:
            raise RuntimeError("Shared memory is disabled.")

        chroma_path = Path(settings.memory_chroma_dir)
        chroma_path.mkdir(parents=True, exist_ok=True)

        self._embedding_function = SentenceTransformerEmbeddingFunction(
            model_name=settings.memory_embedding_model
        )

        self._client = chromadb.PersistentClient(
            path=str(chroma_path)
        )

        self._collection = self._client.get_or_create_collection(
            name=settings.memory_collection_name,
            embedding_function=self._embedding_function,
            metadata={"hnsw:space": "cosine"},
        )

    @property
    def collection(self) -> Collection:
        """Return the initialized memory collection."""
        self._initialize()
        assert self._collection is not None
        return self._collection

    def add_memory(
        self,
        *,
        memory_id: str,
        content: str,
        workspace_id: str,
        user_id: str,
        source_agent: str,
        memory_type: str,
        confidence: float,
    ) -> None:
        """Add or update a memory vector."""
        if not content.strip():
            raise ValueError("Memory content cannot be empty.")

        if not workspace_id.strip() or not user_id.strip():
            raise ValueError("Workspace ID and user ID are required.")

        if not 0.0 <= confidence <= 1.0:
            raise ValueError("Confidence must be between 0 and 1.")

        self.collection.upsert(
            ids=[memory_id],
            documents=[content.strip()],
            metadatas=[
                {
                    "workspace_id": workspace_id,
                    "user_id": user_id,
                    "source_agent": source_agent,
                    "memory_type": memory_type,
                    "confidence": float(confidence),
                }
            ],
        )

    def search_memories(
        self,
        *,
        query: str,
        workspace_id: str,
        user_id: str,
        top_k: int | None = None,
        min_similarity: float | None = None,
    ) -> list[dict[str, Any]]:
        """Search memories belonging to the specified user and workspace."""
        if not query.strip():
            raise ValueError("Memory search query cannot be empty.")

        if not workspace_id.strip() or not user_id.strip():
            raise ValueError("Workspace ID and user ID are required.")

        settings = get_settings()
        requested_top_k = top_k or settings.memory_top_k
        threshold = (
            settings.memory_min_similarity
            if min_similarity is None
            else min_similarity
        )

        if requested_top_k < 1:
            raise ValueError("top_k must be at least 1.")

        if not 0.0 <= threshold <= 1.0:
            raise ValueError("Minimum similarity must be between 0 and 1.")

        collection = self.collection

        results = collection.query(
            query_texts=[query.strip()],
            n_results=requested_top_k,
            where={
                "$and": [
                    {"workspace_id": workspace_id},
                    {"user_id": user_id},
                ]
            },
            include=["documents", "metadatas", "distances"],
        )

        memories: list[dict[str, Any]] = []

        ids = results.get("ids", [[]])[0]
        documents = results.get("documents", [[]])[0]
        metadatas = results.get("metadatas", [[]])[0]
        distances = results.get("distances", [[]])[0]

        for memory_id, document, metadata, distance in zip(
            ids, documents, metadatas, distances
        ):
            if document is None or metadata is None or distance is None:
                continue

            similarity = 1.0 - float(distance)

            if similarity < threshold:
                continue

            memories.append(
                {
                    "memory_id": memory_id,
                    "content": document,
                    "workspace_id": metadata["workspace_id"],
                    "user_id": metadata["user_id"],
                    "source_agent": metadata["source_agent"],
                    "memory_type": metadata["memory_type"],
                    "confidence": metadata["confidence"],
                    "similarity": similarity,
                }
            )

        return memories

    def delete_memory(self, memory_id: str) -> None:
        """Delete a vector by its unique memory ID."""
        if not memory_id.strip():
            raise ValueError("Memory ID cannot be empty.")

        self.collection.delete(ids=[memory_id])

    def delete_user_memories(
        self,
        *,
        workspace_id: str,
        user_id: str,
    ) -> None:
        """Delete all vectors belonging to a specific user and workspace."""
        if not workspace_id.strip() or not user_id.strip():
            raise ValueError("Workspace ID and user ID are required.")

        self.collection.delete(
            where={
                "$and": [
                    {"workspace_id": workspace_id},
                    {"user_id": user_id},
                ]
            }
        )


@lru_cache(maxsize=1)
def get_memory_chroma_store() -> MemoryChromaStore:
    """Return the shared lazy-initialized ChromaDB store."""
    return MemoryChromaStore()
