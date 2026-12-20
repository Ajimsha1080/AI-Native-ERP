"""Tests for review Item 4: incremental tenant_index makes 0 embedding calls and never mutates in-flight engine."""

from datetime import datetime, timedelta, timezone
from unittest.mock import patch
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from packages.config.settings import settings
from packages.database.models import Document, KnowledgeBase, KnowledgeChunk, KnowledgeDocument, Organization
from packages.database.models.knowledge import KnowledgeBaseType
from packages.database.tenant_context import set_tenant_context
from packages.rag.tenant_index import TenantIndex
from tests.conftest import ASYNC_TEST_DB_URL


def _sf():
    engine = create_async_engine(ASYNC_TEST_DB_URL, echo=False)
    return engine, async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


@pytest.mark.asyncio
async def test_adding_1_chunk_to_500_makes_0_embedding_calls_and_returns_new_engine():
    org_id, doc_id, kb_id, kd_id = uuid4(), uuid4(), uuid4(), uuid4()
    dim = settings.embedding_dimension
    base_ts = (datetime.now(timezone.utc) - timedelta(hours=1)).replace(tzinfo=None)
    engine, sf = _sf()
    try:
        async with sf() as session:
            await set_tenant_context(session, org_id)
            session.add(Organization(id=org_id, name="IncIdx", slug=f"inc-{org_id.hex[:8]}"))
            await session.flush()
            session.add(Document(id=doc_id, organization_id=org_id, name="Big", slug=f"b-{doc_id.hex[:6]}", file_name="b.txt"))
            session.add(KnowledgeBase(id=kb_id, organization_id=org_id, name="KB", slug="default", type=KnowledgeBaseType.INTERNAL, status="active"))
            await session.flush()
            session.add(KnowledgeDocument(id=kd_id, knowledge_base_id=kb_id, document_id=doc_id, title="Big", status="indexed", is_indexed=True, chunk_count=500))
            await session.flush()
            vec = [0.1] * dim
            session.add_all([
                KnowledgeChunk(
                    id=uuid4(), knowledge_document_id=kd_id, document_id=doc_id,
                    chunk_index=i, chunk_number=i + 1,
                    content=f"Chunk {i} about operations",
                    embedding=vec, embedding_model=settings.embedding_model, embedding_dimension=dim,
                    meta_data={"department": "global"},
                    created_at=base_ts + timedelta(seconds=i),
                )
                for i in range(500)
            ])
            await session.commit()

        ti = TenantIndex()
        async with sf() as session:
            await set_tenant_context(session, org_id)
            eng1 = await ti.engine_for(session, org_id)
            assert len(eng1._corpus_chunks) == 500

        # Add 1 more chunk with stored vector
        new_chunk_id = uuid4()
        async with sf() as session:
            await set_tenant_context(session, org_id)
            session.add(
                KnowledgeChunk(
                    id=new_chunk_id, knowledge_document_id=kd_id, document_id=doc_id,
                    chunk_index=500, chunk_number=501,
                    content="Newest chunk 500 about warranty terms",
                    embedding=[0.2] * dim, embedding_model=settings.embedding_model, embedding_dimension=dim,
                    meta_data={"department": "global"},
                    created_at=base_ts + timedelta(seconds=1000),
                )
            )
            await session.commit()

        # Indexing the 1 new chunk MUST make 0 embedding calls AND must NOT mutate eng1
        with patch("packages.rag.embedding_service.EmbeddingService.embed_documents", side_effect=AssertionError("Must not re-embed!")):
            async with sf() as session:
                await set_tenant_context(session, org_id)
                eng2 = await ti.engine_for(session, org_id)

        assert eng2 is not eng1, "Incremental update must build a new engine snapshot, never mutate in-flight engine"
        assert len(eng1._corpus_chunks) == 500, "In-flight engine snapshot must remain unchanged"
        assert len(eng2._corpus_chunks) == 501
        assert str(new_chunk_id) in {c["id"] for c in eng2._corpus_chunks}
        assert str(new_chunk_id) in eng2.vector_store._vectors
    finally:
        await engine.dispose()
