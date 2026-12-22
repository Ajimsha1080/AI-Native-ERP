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
from packages.billing.usage import track_llm_usage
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


async def _conversation(
    db: TenantDB, user: CurrentUser, session_id: str, limit: int, graph_name: str = "chat"
) -> List[AgentRun]:
    """The last completed turns of this user's conversation, oldest first."""
    runs = await db.execute(
        select(AgentRun)
        .where(
            AgentRun.organization_id == user.org_id,
            AgentRun.user_id == user.user_id,
            AgentRun.graph_name == graph_name,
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
    from packages.billing.usage import LLMUsage, finalize_reservation

    est_tokens = PlanLimitEnforcer.estimate_reservation_tokens(last_user_message, max_output_tokens=1024, max_rounds=2)
    reservation_id = await PlanLimitEnforcer.reserve_tokens(
        db, org_id, tokens_requested=est_tokens, user_id=current_user.user_id, graph_name="chat", prompt=last_user_message
    )
    await db.commit()

    # -------------------------------------------------------------------------
    # LAYER 1: Ingress & Policy Guardrails (Anti-Spam, Rate Limit, Injection Scrub)
    # -------------------------------------------------------------------------
    is_safe, sanitized_query, rejection = guardrails.validate_input_query(last_user_message)
    if not is_safe:
        await finalize_reservation(
            org_id, reservation_id, LLMUsage(), prompt=last_user_message, response=rejection, status="blocked", session_id=session_id
        )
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
        await finalize_reservation(
            org_id, reservation_id, LLMUsage(), prompt=sanitized_query, status="failed", session_id=session_id
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="AI Service Unavailable: No valid LLM or embedding provider credentials configured on server."
        )

    # Release DB connection before calling the LLM and before finalize_reservation() opens its own session.
    await db.commit()

    # -------------------------------------------------------------------------
    # LAYER 2 - 6: Dispatch across 4-Way Router & Hybrid RAG Engine
    # -------------------------------------------------------------------------
    clean_response: str | None = None
    run_status = "failed"
    latency_ms = 0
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
            clean_response = guardrails.sanitize_output(runtime_res.response_text)
            latency_ms = int(runtime_res.latency_ms)
            run_status = "completed"
    except AgentUnavailableError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
    finally:
        await finalize_reservation(
            org_id,
            reservation_id,
            usage,
            prompt=sanitized_query,
            response=clean_response,
            latency_ms=latency_ms,
            status=run_status,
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
