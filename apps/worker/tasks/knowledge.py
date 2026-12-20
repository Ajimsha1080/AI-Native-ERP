"""Celery tasks for asynchronous document parsing, OCR, chunking, and embedding."""

import logging
import time
import uuid
from typing import Any, Dict, Optional
from uuid import UUID

from sqlalchemy import delete

from apps.worker.runtime import async_task, tenant_session
from packages.billing.usage import record_agent_run, track_llm_usage
from packages.config.settings import settings
from packages.database.models import (
    AuditEvent,
    AuditEventType,
    Document,
    DocumentStatus,
    KnowledgeChunk,
    KnowledgeDocument,
)
from packages.database.models.base import utc_now
from packages.rag.document_parser import document_parser
from packages.rag.embedding_service import embedding_service
from packages.storage import object_store

logger = logging.getLogger("worker.knowledge")


@async_task(bind=True, max_retries=3, name="knowledge.process_document")
async def process_document_task(
    self,
    organization_id: str,
    document_id: str,
    knowledge_document_id: str,
    storage_key: str,
    file_name: str,
    department: str = "global",
    user_id: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Parse, OCR, chunk, and embed an uploaded document from shared object storage.

    Never holds a database connection while waiting for OCR or embedding API calls.
    """
    org_id = UUID(organization_id)
    doc_id = UUID(document_id)
    kd_id = UUID(knowledge_document_id)
    uid = UUID(user_id) if user_id else None
    started = time.perf_counter()

    # 1. Mark processing in a short transaction and release the DB connection
    async with tenant_session(org_id) as session:
        kd = await session.get(KnowledgeDocument, kd_id)
        doc = await session.get(Document, doc_id)
        if not kd or not doc or doc.organization_id != org_id:
            return {"status": "missing", "document_id": document_id}
        doc_title = doc.name
        kd.status = "processing"
        kd.processing_error = None
        await session.commit()

    # 2. Fetch raw bytes, extract text/OCR, chunk, and embed WITHOUT holding a DB connection
    try:
        file_bytes = object_store.get_bytes(storage_key)
        with track_llm_usage() as usage:
            raw_text = document_parser.extract_text(file_bytes, file_name)
            chunks = document_parser.chunk_text(raw_text, chunk_size=500, overlap=50)
            if not chunks:
                raise ValueError("No readable text was found in this file.")
            embeddings = embedding_service.embed_documents([c.content for c in chunks])
    except Exception as exc:
        err_msg = f"{type(exc).__name__}: {str(exc)[:300]}"
        logger.warning("Document %s processing failed (attempt %s): %s", doc_id, self.request.retries + 1, err_msg)
        async with tenant_session(org_id) as session:
            kd = await session.get(KnowledgeDocument, kd_id)
            doc = await session.get(Document, doc_id)
            if kd:
                kd.status = "failed"
                kd.is_indexed = False
                kd.processing_error = err_msg
            if doc:
                doc.status = DocumentStatus.REJECTED
                doc.is_indexed = False
            await session.commit()
        if not isinstance(exc, ValueError) and self.request.retries < self.max_retries:
            raise self.retry(exc=exc, countdown=2 ** self.request.retries)
        return {"status": "failed", "document_id": document_id, "error": err_msg}

    # 3. Persist chunks and mark indexed in a short transaction
    async with tenant_session(org_id) as session:
        kd = await session.get(KnowledgeDocument, kd_id)
        doc = await session.get(Document, doc_id)
        if not kd or not doc:
            return {"status": "missing", "document_id": document_id}

        await session.execute(delete(KnowledgeChunk).where(KnowledgeChunk.knowledge_document_id == kd.id))
        for idx, (c, emb) in enumerate(zip(chunks, embeddings)):
            session.add(
                KnowledgeChunk(
                    id=uuid.uuid4(),
                    knowledge_document_id=kd.id,
                    document_id=doc.id,
                    chunk_index=c.chunk_index,
                    chunk_number=idx + 1,
                    content=c.content,
                    embedding=emb,
                    embedding_model=settings.embedding_model,
                    embedding_dimension=settings.embedding_dimension,
                    meta_data={"department": department},
                )
            )

        doc.extracted_text = raw_text.replace("\x00", "")
        doc.chunk_count = len(chunks)
        doc.is_indexed = True
        doc.status = DocumentStatus.APPROVED

        kd.status = "indexed"
        kd.is_indexed = True
        kd.chunk_count = len(chunks)
        kd.processing_error = None
        kd.index_time = utc_now()

        session.add(
            AuditEvent(
                organization_id=org_id,
                user_id=uid,
                document_id=doc.id,
                document_name=doc_title,
                event_type=AuditEventType.DOCUMENT_UPLOAD,
                event_name=f"Document Indexed for RAG: {doc_title}"[:255],
                description=f"Indexed '{doc_title}' ({len(file_bytes)} bytes) into {len(chunks)} vector chunks.",
                result="success",
            )
        )
        await session.commit()

    if usage.total_tokens:
        await record_agent_run(
            org_id,
            uid,
            "knowledge_indexing",
            f"Index '{doc_title}'",
            None,
            usage,
            int((time.perf_counter() - started) * 1000),
        )

    return {"status": "indexed", "document_id": document_id, "chunks_indexed": len(chunks)}


@async_task(bind=True, name="knowledge.recover_stuck_documents")
async def recover_stuck_documents_task(self, organization_id: str, timeout_minutes: int = 15) -> Dict[str, Any]:
    """Mark documents stuck in 'processing' past timeout_minutes as failed so users can retry."""
    from datetime import datetime, timedelta, timezone
    from sqlalchemy import select

    org_id = UUID(organization_id)
    cutoff = (datetime.now(timezone.utc) - timedelta(minutes=timeout_minutes)).replace(tzinfo=None)
    recovered = 0
    async with tenant_session(org_id) as session:
        stuck = (
            await session.execute(
                select(KnowledgeDocument)
                .join(Document, Document.id == KnowledgeDocument.document_id)
                .where(
                    Document.organization_id == org_id,
                    KnowledgeDocument.status == "processing",
                    KnowledgeDocument.updated_at < cutoff,
                )
            )
        ).scalars().all()
        for kd in stuck:
            kd.status = "failed"
            kd.is_indexed = False
            kd.processing_error = "Worker interrupted while processing; please retry."
            recovered += 1
        await session.commit()
    return {"organization_id": organization_id, "recovered": recovered}


@async_task(bind=True, name="knowledge.recover_all_stuck_documents")
async def recover_all_stuck_documents_task(self, timeout_minutes: int = 15) -> Dict[str, Any]:
    """Queue stuck-document recovery for every active organization."""
    from sqlalchemy import select
    from packages.database.core import AsyncSessionLocal
    from packages.database.models import Organization

    async with AsyncSessionLocal() as session:
        org_ids = (
            await session.execute(select(Organization.id).where(Organization.is_active == True))  # noqa: E712
        ).scalars().all()
    queued = 0
    for oid in org_ids:
        recover_stuck_documents_task.delay(str(oid), timeout_minutes=timeout_minutes)
        queued += 1
    return {"queued": queued}
