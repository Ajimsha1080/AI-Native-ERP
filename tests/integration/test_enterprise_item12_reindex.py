"""Tests for Item 12: never mix vectors from different embedding models and re-index command."""

from unittest.mock import patch
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from packages.config.settings import settings
from packages.database.models import Document, KnowledgeBase, KnowledgeChunk, KnowledgeDocument, Organization
from packages.database.models.knowledge import KnowledgeBaseType
from packages.database.tenant_context import set_tenant_context
from packages.rag.tenant_index import TenantIndex
from scripts.reindex_knowledge import reindex_organization
from tests.conftest import ASYNC_TEST_DB_URL


def _sf():
    engine = create_async_engine(ASYNC_TEST_DB_URL, echo=False)
    return engine, async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


@pytest.mark.asyncio
async def test_tenant_index_never_mixes_models_and_reindex_updates_stale_chunks():
    org_id = uuid4()
    doc_id = uuid4()
    kb_id = uuid4()
    kd_id = uuid4()
    c_old_id = uuid4()
    c_cur_id = uuid4()
    engine, sf = _sf()
    try:
        async with sf() as session:
            await set_tenant_context(session, org_id)
            session.add(Organization(id=org_id, name="Reindex Org", slug=f"reidx-{org_id.hex[:8]}"))
            await session.flush()
            session.add(Document(id=doc_id, organization_id=org_id, name="Guide", slug=f"g-{doc_id.hex[:8]}", file_name="g.txt"))
            session.add(KnowledgeBase(id=kb_id, organization_id=org_id, name="KB", slug="default", type=KnowledgeBaseType.INTERNAL, status="active"))
            await session.flush()
            session.add(KnowledgeDocument(id=kd_id, knowledge_base_id=kb_id, document_id=doc_id, title="Guide", status="indexed", is_indexed=True, chunk_count=2))
            await session.flush()
            session.add(
                KnowledgeChunk(
                    id=c_old_id, knowledge_document_id=kd_id, document_id=doc_id, chunk_index=0, chunk_number=1,
                    content="Old model chunk about travel policy", embedding=[0.1, 0.2],
                    embedding_model="legacy-model-v0", embedding_dimension=2, meta_data={"department": "global"},
                )
            )
            session.add(
                KnowledgeChunk(
                    id=c_cur_id, knowledge_document_id=kd_id, document_id=doc_id, chunk_index=1, chunk_number=2,
                    content="Current model chunk about vacation policy", embedding=[0.5] * settings.embedding_dimension,
                    embedding_model=settings.embedding_model, embedding_dimension=settings.embedding_dimension,
                    meta_data={"department": "global"},
                )
            )
            await session.commit()

        # 1) TenantIndex must exclude legacy-model-v0 chunk
        ti = TenantIndex()
        async with sf() as session:
            await set_tenant_context(session, org_id)
            eng = await ti.engine_for(session, org_id)
            loaded_ids = {c["id"] for c in eng._corpus_chunks}
            assert str(c_cur_id) in loaded_ids
            assert str(c_old_id) not in loaded_ids

        # 2) reindex_organization updates only the stale chunk to the active model
        with patch("scripts.reindex_knowledge.embedding_service.embed_documents", return_value=[[0.9] * settings.embedding_dimension]):
            updated = await reindex_organization(org_id)
        assert updated == 1

        # 3) Now both chunks are searchable under the same model
        ti2 = TenantIndex()
        async with sf() as session:
            await set_tenant_context(session, org_id)
            eng2 = await ti2.engine_for(session, org_id)
            loaded_ids2 = {c["id"] for c in eng2._corpus_chunks}
            assert str(c_cur_id) in loaded_ids2
            assert str(c_old_id) in loaded_ids2
    finally:
        await engine.dispose()
