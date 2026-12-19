"""
Dense vector search for RAG.

Chunks and embeddings are stored in PostgreSQL (`knowledge_chunks`, protected by Row-Level
Security). packages.rag.tenant_index loads those of one organization into a store of this
class, which compares a question with all of them at once as a matrix product.
"""

import logging
from typing import Any, Collection, Dict, List, Optional

import numpy as np

from packages.rag.access import is_visible
from packages.rag.embedding_service import EmbeddingService, embedding_service

logger = logging.getLogger("rag.vector_store")

MIN_SIMILARITY = 0.05


class PGVectorStore:
    """Exact cosine search over the chunk embeddings of one organization."""

    def __init__(self, embedder: Optional[EmbeddingService] = None):
        self.embedder = embedder or embedding_service
        self.dimension = self.embedder.dimension
        self._local_chunks: List[Dict[str, Any]] = []
        self._vectors: Dict[str, np.ndarray] = {}
        self._matrix: Optional[np.ndarray] = None
        self._matrix_ids: List[str] = []

    def _unit_vector(self, values: Any) -> np.ndarray:
        """Normalized float32 vector; zeros (which match nothing) when it is missing or has another size."""
        vector = np.asarray(values if values is not None else [], dtype=np.float32)
        if vector.shape != (self.dimension,):
            return np.zeros(self.dimension, dtype=np.float32)
        norm = float(np.linalg.norm(vector))
        return vector / norm if norm else vector

    def _store(self, record: Dict[str, Any], embedding: Any, positions: Dict[str, int]) -> None:
        chunk_id = record["id"]
        self._vectors[chunk_id] = self._unit_vector(embedding)
        if chunk_id in positions:
            self._local_chunks[positions[chunk_id]] = record
        else:
            positions[chunk_id] = len(self._local_chunks)
            self._local_chunks.append(record)

    def add_documents(
        self,
        collection_name: str,
        documents: List[str],
        metadatas: List[Dict[str, Any]],
        ids: List[str],
        embeddings: Optional[List[List[float]]] = None,
    ) -> bool:
        """Add chunks and their embeddings to this in-memory store."""
        if not documents:
            return True
        self.sync_chunks(
            [
                {"id": doc_id, "content": text, "embedding": embedding, "metadata": meta or {}}
                for doc_id, text, meta, embedding in zip(
                    ids, documents, metadatas, embeddings or self.embedder.embed_documents(documents)
                )
            ]
        )
        return True

    def sync_chunks(self, chunks: List[Dict[str, Any]]) -> None:
        """Add or replace chunks. Chunks that come without an embedding are embedded together."""
        missing = [c for c in chunks if c.get("embedding") is None and c.get("content")]
        computed = dict(
            zip((id(c) for c in missing), self.embedder.embed_documents([c["content"] for c in missing]) if missing else [])
        )
        positions = {chunk["id"]: i for i, chunk in enumerate(self._local_chunks)}
        for c in chunks:
            meta = c.get("metadata") or {}
            tenant_id = meta.get("tenant_id") or c.get("tenant_id")
            embedding = c.get("embedding")
            self._store(
                {
                    "id": str(c.get("id")),
                    "content": c.get("content", ""),
                    "metadata": {**meta, "tenant_id": tenant_id} if tenant_id else meta,
                    "document_title": c.get("document_title") or meta.get("document_title", "Document"),
                    "chunk_index": int(c.get("chunk_index", meta.get("chunk_index", 0))),
                    "department": str(c.get("department") or meta.get("department", "global")),
                    "tenant_id": str(tenant_id) if tenant_id else None,
                },
                embedding if embedding is not None else computed.get(id(c)),
                positions,
            )
        self._matrix = None

    def _scores(self, query_embedding: Any) -> np.ndarray:
        """Cosine similarity of every chunk, in the order of `_local_chunks`."""
        ids = [chunk["id"] for chunk in self._local_chunks]
        matrix = self._matrix
        if matrix is None or ids != self._matrix_ids:
            matrix = np.stack([self._vectors[i] for i in ids])
            self._matrix_ids, self._matrix = ids, matrix
            # The rows of the matrix replace the separate vectors, so each is held only once
            self._vectors = {chunk_id: matrix[row] for row, chunk_id in enumerate(ids)}
        return matrix @ self._unit_vector(query_embedding)

    def query(
        self,
        collection_name: str,
        query_text: str,
        top_k: int = 5,
        scope: Optional[str] = None,
        tenant_id: Optional[str] = None,
        query_embedding: Optional[List[float]] = None,
        allowed_departments: Optional[Collection[str]] = None,
    ) -> List[Dict[str, Any]]:
        """Chunks most similar to the question that the reader may see."""
        if not query_text or not self._local_chunks:
            return []
        if query_embedding is None:
            query_embedding = self.embedder.embed_query(query_text)

        scores = self._scores(query_embedding)
        results: List[Dict[str, Any]] = []
        for row in np.argsort(-scores, kind="stable"):
            if scores[row] <= MIN_SIMILARITY or len(results) >= top_k:
                break
            chunk = self._local_chunks[row]
            if tenant_id and chunk["tenant_id"] and chunk["tenant_id"] != str(tenant_id):
                continue
            if not is_visible(chunk["department"], scope, allowed_departments):
                continue
            results.append({**chunk, "relevance_score": round(min(float(scores[row]), 1.0), 4)})
        return results


vector_store = PGVectorStore()
