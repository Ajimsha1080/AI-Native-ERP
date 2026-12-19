"""Knowledge Base, Document Upload, and RAG Engine Routes."""

import logging
import os
import time
import uuid
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, status, UploadFile, Form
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
from packages.database.models.base import utc_now
from packages.rag.access import EVERYTHING, GLOBAL, normalize_department
from packages.rag.document_parser import IMAGE_EXTENSIONS, UnsupportedDocumentError, document_parser
from packages.config.settings import settings
from packages.rag.embedding_service import embedding_service
from packages.billing.plan_limits import PlanLimitEnforcer
from packages.billing.usage import LLMUsage, record_agent_run, track_llm_usage
from packages.database.models.knowledge import KnowledgeBaseType
from packages.rag.pipeline import RAGResponse
from packages.rag.tenant_index import tenant_index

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
async def list_documents(current_user: CurrentUser, db: TenantDB):
    """List the knowledge documents that this member may read."""
    stmt = (
        select(Document)
        .where(Document.organization_id == current_user.org_id, may_read(current_user))
        .order_by(desc(Document.created_at))
        .limit(50)
    )
    res = await db.execute(stmt)
    docs = res.scalars().all()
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
            "created_at": d.created_at,
        }
        for d in docs
    ]


@router.post("/upload")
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
    Upload a document (PDF, Word, Excel, image, or any text format such as TXT, CSV, MD) and index its text.

    `access_level` is the department that may read it, or "global" for the whole organization.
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
    filename = (file.filename or "uploaded_document")[-200:]
    doc_title = (name or filename)[:255]
    extension = os.path.splitext(filename.lower())[1]
    if b"\x00" in file_bytes[:8192] and extension not in IMAGE_EXTENSIONS | OFFICE_EXTENSIONS | {".pdf"}:
        raise HTTPException(
            status_code=415, detail="Unsupported file type. Upload a PDF, Word (.docx), Excel (.xlsx), image or text file."
        )

    # 1. Extract text and semantic chunks
    await PlanLimitEnforcer.check_token_budget(db, current_user.org_id)
    started = time.perf_counter()
    with track_llm_usage() as usage:
        try:
            raw_text = await run_in_threadpool(document_parser.extract_text, file_bytes, filename)
        except UnsupportedDocumentError as exc:
            raise HTTPException(status_code=415, detail=str(exc)) from exc
    chunks = document_parser.chunk_text(raw_text, chunk_size=500, overlap=50)
    if not chunks:
        raise HTTPException(status_code=422, detail="No readable text was found in this file. If it is a scan, try a sharper one.")

    # 2. Persist Document record
    doc_id = uuid.uuid4()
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
        file_size=len(file_bytes),
        file_extension=extension[:20],
        mime_type=(file.content_type or "application/octet-stream")[:100],
        # Only the text is kept, so it can be indexed again; the original file is not stored
        extracted_text=raw_text.replace("\x00", ""),
        chunk_count=len(chunks),
        category=cat_enum,
        access_level=department,
        status=DocumentStatus.APPROVED,
    )
    db.add(new_doc)
    await db.flush()

    # 3. Persist KnowledgeDocument
    kb_stmt = select(KnowledgeBase).where(KnowledgeBase.organization_id == current_user.org_id).limit(1)
    kb = (await db.execute(kb_stmt)).scalars().first()
    if kb is None:
        # Two first uploads at the same time: the loser of the insert uses the winner's row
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
        status="processing",
        chunk_count=len(chunks),
    )
    db.add(kd)
    await db.flush()

    # 4. Generate Embeddings with exponential backoff & store model/dimension per chunk
    chunk_texts = [c.content for c in chunks]

    try:
        with track_llm_usage() as embedding_usage:
            embeddings = await run_in_threadpool(embedding_service.embed_documents, chunk_texts)
        usage.add(embedding_usage.input_tokens, embedding_usage.output_tokens, embedding_usage.cost_usd)
    except Exception as exc:
        kd.status = "failed"
        kd.is_indexed = False
        kd.processing_error = f"Embedding generation failed: {type(exc).__name__}"
        new_doc.status = DocumentStatus.REJECTED
        await db.commit()
        logger.exception("Embedding of document %s failed", doc_id)
        raise HTTPException(status_code=503, detail="Embedding provider unavailable for indexing.") from exc

    for idx, (c, emb) in enumerate(zip(chunks, embeddings)):
        chunk_uid = uuid.uuid4()
        kc = KnowledgeChunk(
            id=chunk_uid,
            knowledge_document_id=kd.id,
            document_id=new_doc.id,
            chunk_index=c.chunk_index,
            chunk_number=idx + 1,
            content=c.content,
            embedding=emb,
            embedding_model=settings.embedding_model,
            embedding_dimension=settings.embedding_dimension,
            meta_data={"department": department},
        )
        db.add(kc)

    kd.status = "indexed"
    kd.is_indexed = True

    new_doc.is_indexed = True
    kd.index_time = utc_now()

    # 5. Record Audit Event
    audit_ev = AuditEvent(
        organization_id=current_user.org_id,
        user_id=current_user.user_id,
        user_role=current_user.role,
        document_id=new_doc.id,
        document_name=doc_title,
        event_type=AuditEventType.DOCUMENT_UPLOAD,
        event_name=f"Document Indexed for RAG: {doc_title}"[:255],
        description=f"Uploaded '{doc_title}' ({len(file_bytes)} bytes). Generated {len(chunks)} vector chunks.",
        result="success"
    )
    db.add(audit_ev)

    await db.commit()
    await db.refresh(new_doc)
    if usage.total_tokens:
        await record_agent_run(
            current_user.org_id, current_user.user_id, "knowledge_indexing", f"Index '{doc_title}'", None, usage,
            int((time.perf_counter() - started) * 1000),
        )

    return {
        "ok": True,
        "document_id": str(new_doc.id),
        "name": new_doc.name,
        "chunks_indexed": len(chunks),
        "department_scope": department,
        "vector_store": "PostgreSQL with in-memory hybrid search",
        "status": "indexed"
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
    await PlanLimitEnforcer.check_token_budget(db, user.org_id)
    engine = await tenant_index.engine_for(db, user.org_id)
    started = time.perf_counter()
    response = await run_in_threadpool(
        engine.answer_question, question=question, department_scope=scope, top_k=top_k, tenant_id=str(user.org_id),
        allowed_departments=user.readable_departments,
    )
    await record_agent_run(
        user.org_id, user.user_id, "knowledge", question, response.answer, usage,
        int((time.perf_counter() - started) * 1000),
    )
    return response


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

    # 2. Database full-text query fallback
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
