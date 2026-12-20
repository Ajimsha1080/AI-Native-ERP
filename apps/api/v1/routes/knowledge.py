"""Knowledge Base, Document Upload, and RAG Engine Routes."""

import logging
import os
import time
import uuid
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status, UploadFile, Form
from pydantic import BaseModel, Field
from sqlalchemy import delete, desc, func, select, true
from sqlalchemy.dialects.postgresql import insert
from starlette.concurrency import run_in_threadpool

from packages.database.tenant_context import TenantDB
from packages.auth.dependencies import CurrentUser, require_role
from packages.database.models import (
    Document, KnowledgeDocument, KnowledgeChunk, KnowledgeBase,
    AuditEvent, AuditEventType, DocumentCategory, DocumentStatus
)
from packages.rag.access import EVERYTHING, GLOBAL, normalize_department
from packages.rag.document_parser import IMAGE_EXTENSIONS
from packages.config.settings import settings
from packages.billing.plan_limits import PlanLimitEnforcer
from packages.billing.usage import LLMUsage, track_llm_usage
from packages.database.models.knowledge import KnowledgeBaseType
from packages.rag.pipeline import RAGResponse
from packages.rag.tenant_index import tenant_index
from packages.storage import object_store

logger = logging.getLogger("api.knowledge")

router = APIRouter(prefix="/knowledge", tags=["Knowledge Base"])


OFFICE_EXTENSIONS = {".docx", ".xlsx"}


def may_read(user: CurrentUser) -> Any:
    """Query condition that leaves out the documents of departments this member may not read."""
    allowed = user.readable_departments
    if EVERYTHING in allowed:
        return true()
    return func.coalesce(func.nullif(func.lower(Document.access_level), ""), GLOBAL).in_(sorted(allowed))


class QueryRequest(BaseModel):
    question: str = Field(..., min_length=1, max_length=4000)
    # Narrows the search to one department. It cannot add documents the member may not read.
    scope: Optional[str] = "global"
    top_k: Optional[int] = Field(5, ge=1, le=50)


@router.get("/documents")
async def list_documents(
    response: Response,
    current_user: CurrentUser,
    db: TenantDB,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
):
    """List the knowledge documents that this member may read, paginated, with status and errors."""
    base_filter = (Document.organization_id == current_user.org_id, may_read(current_user))
    total = int(
        (await db.execute(select(func.count(Document.id)).where(*base_filter))).scalar_one() or 0
    )
    response.headers["X-Total-Count"] = str(total)
    stmt = (
        select(Document, KnowledgeDocument.status, KnowledgeDocument.processing_error)
        .outerjoin(KnowledgeDocument, KnowledgeDocument.document_id == Document.id)
        .where(*base_filter)
        .order_by(desc(Document.created_at))
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    res = await db.execute(stmt)
    return [
        {
            "id": str(d.id),
            "name": d.name,
            "category": d.category.value if d.category else "other",
            "department": d.access_level or GLOBAL,
            "file_name": d.file_name,
            "file_size": d.file_size,
            "chunk_count": d.chunk_count,
            "is_indexed": d.is_indexed,
            "status": kd_status or ("indexed" if d.is_indexed else "pending"),
            "processing_error": kd_error,
            "created_at": d.created_at,
        }
        for d, kd_status, kd_error in res.all()
    ]


@router.post("/upload", status_code=status.HTTP_202_ACCEPTED)
async def upload_document(
    file: UploadFile,
    current_user: CurrentUser,
    db: TenantDB,
    name: Optional[str] = Form(None),
    category: Optional[str] = Form(None),
    access_level: Optional[str] = Form("global"),
    _: None = Depends(require_role("owner", "admin", "manager")),
):
    """
    Upload a document and queue parsing, OCR, chunking, and embedding on Celery.

    Stores the original bytes in tenant-isolated object storage (never shared disk).
    """
    department = normalize_department(access_level)
    allowed = current_user.readable_departments
    if EVERYTHING not in allowed and department not in allowed:
        raise HTTPException(
            status_code=403, detail="You can only add documents for your own department or for the whole organization."
        )
    file_bytes = await file.read(settings.max_upload_size + 1)
    if len(file_bytes) > settings.max_upload_size:
        raise HTTPException(
            status_code=413, detail=f"The file is larger than {settings.max_upload_size // (1024 * 1024)} MB."
        )
    if not file_bytes:
        raise HTTPException(status_code=422, detail="The uploaded file is empty.")
    filename = (file.filename or "uploaded_document")[-200:]
    doc_title = (name or filename)[:255]
    extension = os.path.splitext(filename.lower())[1]
    if b"\x00" in file_bytes[:8192] and extension not in IMAGE_EXTENSIONS | OFFICE_EXTENSIONS | {".pdf"}:
        raise HTTPException(
            status_code=415, detail="Unsupported file type. Upload a PDF, Word (.docx), Excel (.xlsx), image or text file."
        )
    if extension not in IMAGE_EXTENSIONS | OFFICE_EXTENSIONS | {".pdf"} and not file_bytes.strip():
        raise HTTPException(status_code=422, detail="The uploaded file contains no readable text.")
    if extension in OFFICE_EXTENSIONS:
        import io
        import zipfile
        try:
            with zipfile.ZipFile(io.BytesIO(file_bytes)) as zf:
                zf.namelist()
        except zipfile.BadZipFile as exc:
            raise HTTPException(status_code=415, detail="Invalid or corrupted Office document.") from exc

    await PlanLimitEnforcer.check_token_budget(db, current_user.org_id)

    doc_id = uuid.uuid4()
    storage_key = object_store.build_tenant_key(current_user.org_id, doc_id, filename)
    await run_in_threadpool(object_store.put_bytes, storage_key, file_bytes, file.content_type)

    cat_enum = DocumentCategory.OTHER
    if category in {c.value for c in DocumentCategory}:
        cat_enum = DocumentCategory(category)
    elif "invoice" in filename.lower():
        cat_enum = DocumentCategory.INVOICE
    elif "sop" in filename.lower() or "policy" in filename.lower():
        cat_enum = DocumentCategory.POLICY

    new_doc = Document(
        id=doc_id,
        organization_id=current_user.org_id,
        owner_id=current_user.user_id,
        name=doc_title,
        slug=f"{doc_title.lower().replace(' ', '-')[:60]}-{doc_id.hex[:12]}",
        file_name=filename,
        storage_type="s3" if object_store._use_s3() else "local",
        storage_path=storage_key,
        file_size=len(file_bytes),
        file_extension=extension[:20],
        mime_type=(file.content_type or "application/octet-stream")[:100],
        extracted_text=None,
        chunk_count=0,
        is_indexed=False,
        category=cat_enum,
        access_level=department,
        status=DocumentStatus.DRAFT,
    )
    db.add(new_doc)
    await db.flush()

    kb_stmt = select(KnowledgeBase).where(KnowledgeBase.organization_id == current_user.org_id).limit(1)
    kb = (await db.execute(kb_stmt)).scalars().first()
    if kb is None:
        await db.execute(
            insert(KnowledgeBase)
            .values(
                id=uuid.uuid4(), organization_id=current_user.org_id, name="Company documents", slug="default",
                type=KnowledgeBaseType.INTERNAL, status="active",
            )
            .on_conflict_do_nothing(constraint="uix_knowledge_base_organization_slug")
        )
        kb = (await db.execute(kb_stmt)).scalars().one()

    kd = KnowledgeDocument(
        id=uuid.uuid4(),
        knowledge_base_id=kb.id,
        document_id=new_doc.id,
        title=doc_title,
        status="pending",
        is_indexed=False,
        chunk_count=0,
    )
    db.add(kd)
    await db.commit()

    from apps.worker.tasks.knowledge import process_document_task

    try:
        task = process_document_task.delay(
            organization_id=str(current_user.org_id),
            document_id=str(new_doc.id),
            knowledge_document_id=str(kd.id),
            storage_key=storage_key,
            file_name=filename,
            department=department,
            user_id=str(current_user.user_id),
        )
    except Exception as exc:
        kd.status = "failed"
        kd.processing_error = f"Queue unavailable: {type(exc).__name__}"
        await db.commit()
        logger.warning("Failed to enqueue document %s for processing: %s", new_doc.id, exc)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Document processing queue is temporarily unavailable. Use retry once it recovers.",
        ) from exc

    return {
        "ok": True,
        "document_id": str(new_doc.id),
        "knowledge_document_id": str(kd.id),
        "name": new_doc.name,
        "department_scope": department,
        "status": "pending",
        "task_id": getattr(task, "id", None),
    }


@router.post("/documents/{document_id}/retry", status_code=status.HTTP_202_ACCEPTED)
async def retry_document_indexing(
    document_id: uuid.UUID,
    current_user: CurrentUser,
    db: TenantDB,
    _: None = Depends(require_role("owner", "admin", "manager")),
):
    """Re-queue parsing, OCR, and embedding for a failed or pending document."""
    doc = (
        await db.execute(
            select(Document).where(
                Document.id == document_id, Document.organization_id == current_user.org_id, may_read(current_user)
            )
        )
    ).scalar_one_or_none()
    if doc is None:
        raise HTTPException(status_code=404, detail="Document not found")
    kd = (
        await db.execute(select(KnowledgeDocument).where(KnowledgeDocument.document_id == doc.id))
    ).scalar_one_or_none()
    if kd is None or not doc.storage_path:
        raise HTTPException(status_code=400, detail="Original uploaded file is not available for retry.")
    kd.status = "pending"
    kd.processing_error = None
    doc.status = DocumentStatus.DRAFT
    await db.commit()

    from apps.worker.tasks.knowledge import process_document_task

    try:
        task = process_document_task.delay(
            organization_id=str(current_user.org_id),
            document_id=str(doc.id),
            knowledge_document_id=str(kd.id),
            storage_key=doc.storage_path,
            file_name=doc.file_name,
            department=doc.access_level or GLOBAL,
            user_id=str(current_user.user_id),
        )
    except Exception as exc:
        kd.status = "failed"
        kd.processing_error = f"Queue unavailable: {type(exc).__name__}"
        await db.commit()
        logger.warning("Failed to re-enqueue document %s for processing: %s", doc.id, exc)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Document processing queue is temporarily unavailable. Please try again later.",
        ) from exc
    return {
        "ok": True,
        "document_id": str(doc.id),
        "status": "pending",
        "task_id": getattr(task, "id", None),
    }


@router.post("/query", response_model=RAGResponse)
async def query_advanced_rag(
    payload: QueryRequest,
    current_user: CurrentUser,
    db: TenantDB,
):
    """
    Answers from the documents this member may read:
    Question -> Intent -> Query Rewrite -> Hybrid Retrieval (Dense+BM25) ->
    RRF -> Reranking -> Context Assembly -> LLM Synthesis -> Grounding Verification -> Answer with Citations.
    """
    with track_llm_usage() as usage:
        response = await _answer(db, current_user, payload.question, payload.scope, payload.top_k or 5, usage)
    return response


async def _answer(
    db: TenantDB, user: CurrentUser, question: str, scope: Optional[str], top_k: int, usage: LLMUsage
) -> RAGResponse:
    """Answer from this tenant's documents, within the plan's token budget."""
    from packages.billing.usage import finalize_reservation

    est_tokens = PlanLimitEnforcer.estimate_reservation_tokens(question, max_output_tokens=1024, max_rounds=1)
    reservation_id = await PlanLimitEnforcer.reserve_tokens(
        db, user.org_id, tokens_requested=est_tokens, user_id=user.user_id, graph_name="knowledge", prompt=question
    )
    engine = await tenant_index.engine_for(db, user.org_id)
    # Release the open DB transaction/connection before waiting on the AI model.
    await db.commit()
    started = time.perf_counter()
    answer_text: Optional[str] = None
    run_status = "failed"
    try:
        response = await run_in_threadpool(
            engine.answer_question, question=question, department_scope=scope, top_k=top_k, tenant_id=str(user.org_id),
            allowed_departments=user.readable_departments,
        )
        answer_text = response.answer
        run_status = "completed"
        return response
    finally:
        await finalize_reservation(
            user.org_id,
            reservation_id,
            usage,
            prompt=question,
            response=answer_text,
            latency_ms=int((time.perf_counter() - started) * 1000),
            status=run_status,
        )


@router.get("/search")
async def search_knowledge(
    q: str,
    current_user: CurrentUser,
    db: TenantDB,
    scope: Optional[str] = "global",
):
    """Semantic hybrid search across indexed knowledge chunks with RRF scoring and citations."""
    with track_llm_usage() as usage:
        rag_res = await _answer(db, current_user, q, scope, 5, usage)
    if rag_res.citations:
        return {
            "query": q,
            "scope": scope,
            "engine": "Hybrid search (embeddings + BM25 + RRF)",
            "intent": rag_res.intent,
            "rewritten_queries": rag_res.rewritten_queries,
            "answer": rag_res.answer,
            "citations": [c.model_dump() for c in rag_res.citations],
            "grounding": rag_res.grounding,
            "pipeline_stages": rag_res.pipeline_stages
        }

    # 2. Database full-text query fallback (re-apply tenant context after transaction release)
    from packages.database.tenant_context import set_tenant_context
    await set_tenant_context(db, current_user.org_id)
    stmt = (
        select(KnowledgeChunk, KnowledgeDocument)
        .join(KnowledgeDocument, KnowledgeChunk.knowledge_document_id == KnowledgeDocument.id)
        .join(Document, Document.id == KnowledgeDocument.document_id)
        .where(Document.organization_id == current_user.org_id, may_read(current_user))
    )
    if q and q.strip():
        stmt = stmt.where(
            KnowledgeChunk.content.icontains(q.strip(), autoescape=True)
            | KnowledgeDocument.title.icontains(q.strip(), autoescape=True)
        )
    stmt = stmt.limit(10)
    res = await db.execute(stmt)
    rows = res.all()

    results = []
    for chunk, doc in rows:
        results.append({
            "document_title": doc.title,
            "chunk_index": chunk.chunk_index,
            "content": chunk.content,
            "department": (chunk.meta_data or {}).get("department", "global"),
        })

    return {
        "query": q,
        "scope": scope,
        "engine": "Relational Index Fallback",
        "results": results
    }


@router.delete("/documents/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_document(
    document_id: uuid.UUID,
    current_user: CurrentUser,
    db: TenantDB,
    _: None = Depends(require_role("owner", "admin", "manager")),
):
    """Delete a document with its text and embeddings. It is no longer searchable afterwards."""
    document = (
        await db.execute(
            select(Document).where(
                Document.id == document_id, Document.organization_id == current_user.org_id, may_read(current_user)
            )
        )
    ).scalar_one_or_none()
    if document is None:
        raise HTTPException(status_code=404, detail="Document not found")
    name = document.name
    storage_key = document.storage_path
    await db.execute(delete(Document).where(Document.id == document_id))
    db.add(
        AuditEvent(
            organization_id=current_user.org_id,
            user_id=current_user.user_id,
            user_role=current_user.role,
            document_name=name,
            event_type=AuditEventType.DOCUMENT_DELETE,
            event_name=f"Document deleted: {name}"[:255],
            description="The document, its text and its embeddings were deleted.",
            result="success",
        )
    )
    await db.commit()
    if storage_key:
        await run_in_threadpool(object_store.delete_object, storage_key)
