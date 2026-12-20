"""
Search index per tenant, built from the chunks stored in PostgreSQL.

Each API process keeps the indexes it needs in memory. Before every use it compares the
index with the database, so documents that were uploaded through another process, or removed,
are picked up, and nothing is lost when the process restarts.
"""

import asyncio
import logging
from collections import OrderedDict
from typing import Any, Dict, List, Tuple
from uuid import UUID

import numpy as np
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from packages.config.settings import settings
from packages.database.models import Document, KnowledgeChunk, KnowledgeDocument
from packages.rag.graph_rag import GraphRAGEngine
from packages.rag.pipeline import AdvancedRAGEngine
from packages.rag.vector_store import PGVectorStore

logger = logging.getLogger("rag.tenant_index")

MAX_TENANTS_IN_MEMORY = 50
MAX_CHUNKS_PER_TENANT = 20_000
# One chunk takes about 10 KB (vector, text and keywords), so this is roughly 1 GB per process
MAX_CHUNKS_IN_MEMORY = 100_000
LOAD_BATCH = 1_000

Version = Tuple[int, Any]


class TenantIndex:
    """Cache of one search engine per organization."""

    def __init__(self) -> None:
        self._engines: "OrderedDict[UUID, Tuple[Version, AdvancedRAGEngine]]" = OrderedDict()
        self._locks: Dict[UUID, asyncio.Lock] = {}

    @staticmethod
    def _tenant_chunks(query: Any, organization_id: UUID) -> Any:
        return (
            query.select_from(KnowledgeChunk)
            .join(KnowledgeDocument, KnowledgeDocument.id == KnowledgeChunk.knowledge_document_id)
            .join(Document, Document.id == KnowledgeDocument.document_id)
            .where(
                Document.organization_id == organization_id,
                KnowledgeDocument.is_indexed == True,  # noqa: E712
                KnowledgeChunk.embedding_model == settings.embedding_model,
                KnowledgeChunk.embedding_dimension == settings.embedding_dimension,
            )
        )

    async def engine_for(self, session: AsyncSession, organization_id: UUID) -> AdvancedRAGEngine:
        """Search engine that holds the documents of this organization and no others."""
        lock = self._locks.setdefault(organization_id, asyncio.Lock())
        async with lock:
            version: Version = tuple(
                (
                    await session.execute(
                        self._tenant_chunks(
                            select(func.count(KnowledgeChunk.id), func.max(KnowledgeChunk.created_at)), organization_id
                        )
                    )
                ).one()
            )
            cached = self._engines.get(organization_id)
            if cached and cached[0] == version:
                self._engines.move_to_end(organization_id)
                return cached[1]

            # Incremental append: when only new chunks were added (no deletions) and within cap,
            # fetch and index only the delta in a worker thread without blocking other requests.
            if (
                cached
                and cached[0][1] is not None
                and version[0] > cached[0][0]
                and version[0] <= MAX_CHUNKS_PER_TENANT
            ):
                delta_rows = (
                    await session.execute(
                        self._tenant_chunks(
                            select(
                                KnowledgeChunk.id, KnowledgeChunk.content, KnowledgeChunk.embedding,
                                KnowledgeChunk.chunk_index, KnowledgeChunk.meta_data, KnowledgeDocument.title,
                            ),
                            organization_id,
                        )
                        .where(KnowledgeChunk.created_at > cached[0][1])
                        .order_by(KnowledgeChunk.created_at.asc(), KnowledgeChunk.chunk_index)
                    )
                ).all()
                if len(delta_rows) == version[0] - cached[0][0]:
                    tenant = str(organization_id)
                    new_chunks = [
                        {
                            "id": str(chunk_id),
                            "content": content,
                            "embedding": np.asarray(embedding or [], dtype=np.float32),
                            "document_title": title,
                            "chunk_index": index,
                            "department": (meta or {}).get("department", "global"),
                            "tenant_id": tenant,
                            "metadata": {"tenant_id": tenant},
                        }
                        for chunk_id, content, embedding, index, meta, title in delta_rows
                    ]
                    old_engine = cached[1]
                    new_engine = await asyncio.to_thread(self._append, old_engine, new_chunks)
                    self._engines[organization_id] = (version, new_engine)
                    self._engines.move_to_end(organization_id)
                    return new_engine

            if version[0] > MAX_CHUNKS_PER_TENANT:
                logger.warning(
                    "Organization %s has %d chunks; only the newest %d are searchable",
                    organization_id, version[0], MAX_CHUNKS_PER_TENANT,
                )
            tenant = str(organization_id)
            chunks: List[Dict[str, Any]] = []
            # In batches: embeddings are large as JSON, and compact once they are converted
            result = await session.stream(
                self._tenant_chunks(
                    select(
                        KnowledgeChunk.id, KnowledgeChunk.content, KnowledgeChunk.embedding,
                        KnowledgeChunk.chunk_index, KnowledgeChunk.meta_data, KnowledgeDocument.title,
                    ),
                    organization_id,
                )
                .order_by(KnowledgeChunk.created_at.desc(), KnowledgeChunk.chunk_index)
                .limit(MAX_CHUNKS_PER_TENANT)
            )
            async for rows in result.partitions(LOAD_BATCH):
                chunks += [
                    {
                        "id": str(chunk_id),
                        "content": content,
                        "embedding": np.asarray(embedding or [], dtype=np.float32),
                        "document_title": title,
                        "chunk_index": index,
                        "department": (meta or {}).get("department", "global"),
                        "tenant_id": tenant,
                        "metadata": {"tenant_id": tenant},
                    }
                    for chunk_id, content, embedding, index, meta, title in rows
                ]
            engine = await asyncio.to_thread(self._build, chunks)
            self._engines[organization_id] = (version, engine)
            self._engines.move_to_end(organization_id)
            while len(self._engines) > 1 and (
                len(self._engines) > MAX_TENANTS_IN_MEMORY
                or sum(stored[0] for stored, _ in self._engines.values()) > MAX_CHUNKS_IN_MEMORY
            ):
                evicted, _ = self._engines.popitem(last=False)
                self._locks.pop(evicted, None)
            return engine

    def drop(self, organization_id: UUID) -> None:
        """Evict a tenant's cached RAG index from memory."""
        self._engines.pop(organization_id, None)
        self._locks.pop(organization_id, None)

    @staticmethod
    def _build(chunks: List[Dict[str, Any]]) -> AdvancedRAGEngine:
        engine = AdvancedRAGEngine(vector_store_instance=PGVectorStore(), graph_rag_instance=GraphRAGEngine())
        engine.sync_corpus_for_sparse(chunks)
        for chunk in chunks:
            chunk.pop("embedding", None)  # the vector store holds its own copy
        engine._corpus_chunks = list(chunks)
        return engine

    @staticmethod
    def _append(old_engine: AdvancedRAGEngine, new_chunks: List[Dict[str, Any]]) -> AdvancedRAGEngine:
        """Build a new engine snapshot reusing stored vectors (0 embedding calls, never mutates old_engine)."""
        existing_vectors = dict(old_engine.vector_store._vectors)
        reused: List[Dict[str, Any]] = []
        for c in list(getattr(old_engine, "_corpus_chunks", []) or []):
            rec = dict(c)
            vec = existing_vectors.get(rec["id"])
            rec["embedding"] = vec if vec is not None else np.zeros(old_engine.vector_store.dimension, dtype=np.float32)
            reused.append(rec)
        merged = reused + [dict(c) for c in new_chunks]
        new_engine = AdvancedRAGEngine(vector_store_instance=PGVectorStore(), graph_rag_instance=GraphRAGEngine())
        new_engine.sync_corpus_for_sparse(merged)
        for c in merged:
            c.pop("embedding", None)
        new_engine._corpus_chunks = merged
        return new_engine


tenant_index = TenantIndex()
