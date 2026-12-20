"""
Layer 1: Ingress & Policy Guardrails Chat API.

Coordinates the 6-Layer Architecture:
- Layer 1: Ingress & Policy Guardrails (Rate Limiting, Tenant Quota, Prompt Injection)
- Layer 2: Intent Classification & 4-Way Routing (agent_runtime.py)
- Layer 3: Query Reformulation (query_rewrite.py)
- Layer 4: Hybrid RAG Engine (rag_engine.py & embedding_service.py)
- Layer 5: Anti-Hallucination Guardrail Decision Gate (rag_engine.py)
- Layer 6: LLM Gateway & Synthesis (llm_service.py)
"""

from typing import List, Literal, Optional

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import select

from packages.security.guardrails import guardrails
from packages.agents.agent_runtime import agent_runtime, AgentRuntimeResponse
from packages.agents.base import AgentUnavailableError
from packages.ai.litellm_gateway import llm_configured
from packages.auth.dependencies import CurrentUser
from packages.billing.usage import record_agent_run, track_llm_usage
from packages.database.models.erp.agent_runs import AgentRun
from packages.database.tenant_context import TenantDB

router = APIRouter(prefix="/chat", tags=["chat"])


HISTORY_MESSAGES = 10


class ChatMessage(BaseModel):
    # No "system": a client must not be able to add instructions for the model
    role: Literal["user", "assistant"]
    content: str = Field(..., max_length=20_000)


class ChatRequest(BaseModel):
    messages: List[ChatMessage] = Field(..., max_length=200)
    session_id: Optional[str] = Field("default-session", max_length=100)
    scope: Optional[str] = None


async def _conversation(db: TenantDB, user: CurrentUser, session_id: str, limit: int) -> List[AgentRun]:
    """The last completed turns of this user's conversation, oldest first."""
    runs = await db.execute(
        select(AgentRun)
        .where(
            AgentRun.organization_id == user.org_id,
            AgentRun.user_id == user.user_id,
            AgentRun.graph_name == "chat",
            AgentRun.session_id == session_id,
            AgentRun.response.is_not(None),
        )
        .order_by(AgentRun.created_at.desc())
        .limit(limit)
    )
    return list(reversed(runs.scalars().all()))


@router.get("/history")
async def chat_history(
    current_user: CurrentUser, db: TenantDB, session_id: str = Query("default-session", max_length=100)
):
    """Earlier messages of the caller's own conversation."""
    messages = []
    for run in await _conversation(db, current_user, session_id, 50):
        messages += [{"role": "user", "content": run.prompt}, {"role": "assistant", "content": run.response}]
    return {"session_id": session_id, "messages": messages}


@router.post("")
async def chat_with_agent(
    request: ChatRequest,
    current_user: CurrentUser,
    db: TenantDB,
):
    """
    6-Layer Agent & RAG Ingress Orchestrator:
    Ingress Guardrails -> Intent Routing -> Query Rewrite -> Hybrid RAG -> Groundedness Gate -> LLM Gateway
    """
    if not request.messages:
        return {"response": "Hello! I am your Enterprise ERP Orchestrator. How can I assist with your operations today?"}

    last_user_message = request.messages[-1].content
    session_id = request.session_id or "default-session"
    org_id = current_user.org_id

    from packages.billing.plan_limits import PlanLimitEnforcer
    await PlanLimitEnforcer.check_token_budget(db, org_id, tokens_requested=100)

    # -------------------------------------------------------------------------
    # LAYER 1: Ingress & Policy Guardrails (Anti-Spam, Rate Limit, Injection Scrub)
    # -------------------------------------------------------------------------
    is_safe, sanitized_query, rejection = guardrails.validate_input_query(last_user_message)
    if not is_safe:
        return {
            "branch": "guardrail_blocked",
            "response": f"⚠️ {rejection}",
            "is_grounded": False,
            "citations": []
        }

    # Format multi-turn history for contextual query rewriter
    chat_history = [{"role": m.role, "content": m.content} for m in request.messages[:-1]][-HISTORY_MESSAGES:]
    if not chat_history:
        # A reloaded page sends only the new message; continue the stored conversation
        for run in await _conversation(db, current_user, session_id, HISTORY_MESSAGES // 2):
            chat_history += [{"role": "user", "content": run.prompt}, {"role": "assistant", "content": run.response}]

    if not llm_configured():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="AI Service Unavailable: No valid LLM or embedding provider credentials configured on server."
        )

    # Release the open DB connection/transaction before calling the LLM and
    # before record_agent_run() opens its own session (prevents lock/pool exhaustion).
    await db.commit()

    # -------------------------------------------------------------------------
    # LAYER 2 - 6: Dispatch across 4-Way Router & Hybrid RAG Engine
    # -------------------------------------------------------------------------
    try:
        with track_llm_usage() as usage:
            runtime_res: AgentRuntimeResponse = await agent_runtime.dispatch(
                query=sanitized_query,
                organization_id=org_id,
                chat_history=chat_history,
                scope=request.scope,
                user_id=current_user.user_id,
                user_role=current_user.role,
                readable_departments=current_user.readable_departments,
            )
    except AgentUnavailableError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc

    # Sanitize outgoing response text to guarantee no PII, credit cards, or secrets leak
    clean_response = guardrails.sanitize_output(runtime_res.response_text)

    await record_agent_run(
        org_id, current_user.user_id, "chat", sanitized_query, clean_response, usage, int(runtime_res.latency_ms),
        session_id=session_id,
    )

    return {
        "branch": runtime_res.branch,
        "intent_description": runtime_res.intent_description,
        "response": clean_response,
        "latency_ms": runtime_res.latency_ms,
        "citations": runtime_res.citations,
        "groundedness_score": runtime_res.groundedness_score,
        "data": runtime_res.data
    }
