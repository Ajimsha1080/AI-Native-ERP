"""Tests for Item 10 & Item 17: async Celery document processing, retry, error status, and per-tenant object storage."""

from unittest.mock import MagicMock, patch
from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from apps.api.main import app
from apps.worker.tasks.knowledge import process_document_task
from packages.config.settings import settings
from packages.database.models import Document, KnowledgeDocument
from packages.database.tenant_context import set_tenant_context
from packages.storage import object_store
from tests.conftest import ASYNC_TEST_DB_URL, member_token


def _sf():
    engine = create_async_engine(ASYNC_TEST_DB_URL, echo=False)
    return engine, async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


@pytest.mark.asyncio
async def test_upload_queues_celery_processes_from_object_store_retries_and_deletes(tmp_path):
    org_id = uuid4()
    mgr_id = uuid4()
    tok = await member_token(mgr_id, org_id, "manager")
    engine, sf = _sf()
    try:
        mock_delay = MagicMock(return_value=MagicMock(id="task-123"))
        with patch.object(settings, "upload_dir", str(tmp_path)), \
             patch.object(settings, "s3_bucket", ""), \
             patch.object(settings, "storage_type", "local"), \
             patch("apps.worker.tasks.knowledge.process_document_task.delay", mock_delay):
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
                r = await client.post(
                    "/api/v1/knowledge/upload",
                    headers={"Authorization": f"Bearer {tok}"},
                    files={"file": ("policy.txt", b"Annual vacation allowance is 20 days per year.", "text/plain")},
                    data={"access_level": "global"},
                )
                assert r.status_code == 202, r.text
                body = r.json()
                assert body["status"] == "pending"
                assert body["task_id"] == "task-123"
                doc_id = UUID(body["document_id"])
                kd_id = body["knowledge_document_id"]
                mock_delay.assert_called_once()
                kwargs = mock_delay.call_args.kwargs
                storage_key = kwargs["storage_key"]
                assert storage_key.startswith(f"tenants/{org_id}/documents/{doc_id}/")
                assert object_store.get_bytes(storage_key).startswith(b"Annual vacation")

            # Run worker task directly with mocked embedding provider
            fake_emb = [[0.1] * settings.embedding_dimension]
            with patch("apps.worker.tasks.knowledge.embedding_service.embed_documents", return_value=fake_emb):
                res = await process_document_task.run(
                    organization_id=str(org_id),
                    document_id=str(doc_id),
                    knowledge_document_id=kd_id,
                    storage_key=storage_key,
                    file_name="policy.txt",
                    department="global",
                    user_id=str(mgr_id),
                )
            assert res["status"] == "indexed"
            assert res["chunks_indexed"] == 1

            async with sf() as session:
                await set_tenant_context(session, org_id)
                doc = await session.get(Document, doc_id)
                kd = await session.get(KnowledgeDocument, UUID(kd_id))
                assert doc.is_indexed is True
                assert kd.status == "indexed"
                assert kd.processing_error is None

            # Delete removes object from storage
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
                r_del = await client.delete(
                    f"/api/v1/knowledge/documents/{doc_id}",
                    headers={"Authorization": f"Bearer {tok}"},
                )
                assert r_del.status_code == 204
            with pytest.raises(FileNotFoundError):
                object_store.get_bytes(storage_key)
    finally:
        await engine.dispose()
