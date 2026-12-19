"""
Re-index knowledge document chunks using the currently configured embedding model.

Usage:
    python -m scripts.reindex_knowledge
    python -m scripts.reindex_knowledge --organization-id <uuid>
"""

import argparse
import asyncio
import logging
from typing import Optional
from uuid import UUID

from sqlalchemy import select

from packages.config.settings import settings
from packages.database.core import AsyncSessionLocal
from packages.database.models import Document, KnowledgeChunk, KnowledgeDocument, Organization
from packages.database.tenant_context import set_tenant_context
from packages.rag.embedding_service import embedding_service

logger = logging.getLogger("scripts.reindex")


async def reindex_organization(organization_id: UUID, batch_size: int = 64) -> int:
    """Re-embed all chunks in an organization whose model/dimension differs from current settings."""
    updated = 0
    async with AsyncSessionLocal() as session:
        await set_tenant_context(session, organization_id)
        rows = (
            await session.execute(
                select(KnowledgeChunk)
                .join(KnowledgeDocument, KnowledgeDocument.id == KnowledgeChunk.knowledge_document_id)
                .join(Document, Document.id == KnowledgeDocument.document_id)
                .where(
                    Document.organization_id == organization_id,
                    (KnowledgeChunk.embedding_model != settings.embedding_model)
                    | (KnowledgeChunk.embedding_dimension != settings.embedding_dimension)
                    | KnowledgeChunk.embedding_model.is_(None),
                )
            )
        ).scalars().all()
        chunk_data = [(c.id, c.content) for c in rows]

    for i in range(0, len(chunk_data), batch_size):
        batch = chunk_data[i : i + batch_size]
        embeddings = embedding_service.embed_documents([text for _, text in batch])
        async with AsyncSessionLocal() as session:
            await set_tenant_context(session, organization_id)
            for (cid, _), emb in zip(batch, embeddings):
                chunk = await session.get(KnowledgeChunk, cid)
                if chunk is not None:
                    chunk.embedding = emb
                    chunk.embedding_model = settings.embedding_model
                    chunk.embedding_dimension = settings.embedding_dimension
                    updated += 1
            await session.commit()
    return updated


async def main(organization_id: Optional[str] = None) -> int:
    if organization_id:
        org_ids = [UUID(organization_id)]
    else:
        async with AsyncSessionLocal() as session:
            org_ids = list((await session.execute(select(Organization.id))).scalars().all())
    total = 0
    for oid in org_ids:
        count = await reindex_organization(oid)
        logger.info("Re-indexed %d chunks for org %s using %s", count, oid, settings.embedding_model)
        total += count
    return total


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Re-index knowledge chunks to the active embedding model.")
    parser.add_argument("--organization-id", default=None, help="Limit re-indexing to one organization UUID.")
    args = parser.parse_args()
    total = asyncio.run(main(args.organization_id))
    print(f"Re-indexed {total} chunks to {settings.embedding_model} ({settings.embedding_dimension}d).")
