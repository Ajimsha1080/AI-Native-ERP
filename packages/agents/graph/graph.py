"""
LangGraph Multi-Agent Orchestrator for ERP.

Builds the StateGraph with:
- Token budget pre-check
- Supervisor routing node
- Specialist agent nodes (Inventory, Sales, Purchasing, Finance, General)
- Audit logging of runs and latency
"""

import time
from uuid import UUID
from typing import Any, Collection, Dict, Optional

from langgraph.graph import StateGraph, END
from langchain_core.messages import HumanMessage

from packages.agents.assistant import run_assistant
from packages.ai.litellm_gateway import llm_configured
from packages.agents.graph.state import ERPAgentState
from packages.agents.graph.agents.specialists import SupervisorAgent, SpecialistAgents
from packages.database.core import AsyncSessionLocal
from packages.database.tenant_context import set_tenant_context
from packages.billing.plan_limits import PlanLimitEnforcer
from packages.billing.usage import record_agent_run, track_llm_usage


async def check_token_budget(organization_id: UUID) -> None:
    """Raise 402 when the plan's daily token budget is used up or the subscription is suspended."""
    async with AsyncSessionLocal() as session:
        await set_tenant_context(session, organization_id)
        await PlanLimitEnforcer.check_token_budget(session, organization_id)
        await session.commit()


def build_erp_graph():
    """Builds and compiles the multi-agent ERP LangGraph."""
    workflow = StateGraph(ERPAgentState)

    # Add Nodes
    workflow.add_node("supervisor", SupervisorAgent.route)
    workflow.add_node("inventory_agent", SpecialistAgents.inventory_agent)
    workflow.add_node("sales_agent", SpecialistAgents.sales_agent)
    workflow.add_node("purchasing_agent", SpecialistAgents.purchasing_agent)
    workflow.add_node("finance_agent", SpecialistAgents.finance_agent)
    workflow.add_node("general_agent", SpecialistAgents.general_agent)

    # Set Entry Point
    workflow.set_entry_point("supervisor")

    # Conditional Routing from Supervisor
    workflow.add_conditional_edges(
        "supervisor",
        lambda state: state["next_agent"],
        {
            "inventory_agent": "inventory_agent",
            "sales_agent": "sales_agent",
            "purchasing_agent": "purchasing_agent",
            "finance_agent": "finance_agent",
            "general_agent": "general_agent",
        }
    )

    # Specialist agents return to END
    workflow.add_edge("inventory_agent", END)
    workflow.add_edge("sales_agent", END)
    workflow.add_edge("purchasing_agent", END)
    workflow.add_edge("finance_agent", END)
    workflow.add_edge("general_agent", END)

    return workflow.compile()


erp_graph = build_erp_graph()


async def _run_with_model(
    organization_id: UUID, user_id: UUID, user_role: str, prompt: str, session_id: Optional[str],
    readable_departments: Optional[Collection[str]], agent: Optional[Any], start_time: float,
) -> Dict[str, Any]:
    name = agent.name if agent else "ERP Assistant"
    with track_llm_usage() as usage:
        try:
            result = await run_assistant(
                prompt, organization_id, user_id, user_role, readable_departments=readable_departments, agent=agent
            )
        except Exception:
            await record_agent_run(
                organization_id, user_id, "erp_assistant", prompt, None, usage,
                int((time.time() - start_time) * 1000), status="failed", session_id=session_id,
            )
            raise
    duration_ms = int((time.time() - start_time) * 1000)
    await record_agent_run(
        organization_id, user_id, "erp_assistant", prompt, result["output"], usage, duration_ms, session_id=session_id
    )
    return {
        "response": result["output"],
        "tokens_used": usage.total_tokens,
        "cost_usd": usage.cost_usd,
        "latency_ms": duration_ms,
        "routed_to": name,
        "tool_calls": result["tool_calls"],
    }


async def run_erp_agent(
    organization_id: UUID,
    user_id: UUID,
    user_role: str,
    prompt: str,
    session_id: Optional[str] = None,
    readable_departments: Optional[Collection[str]] = None,
    agent: Optional[Any] = None,
) -> Dict[str, Any]:
    """
    Answer a request with a model that uses the ERP tools, within the token budget.

    `agent` is the configured Agent to run; without it the general assistant answers. On a
    server without a model key the keyword graph below gives fixed replies.
    """
    await check_token_budget(organization_id)
    start_time = time.time()
    if llm_configured():
        return await _run_with_model(
            organization_id, user_id, user_role, prompt, session_id, readable_departments, agent, start_time
        )

    initial_state: ERPAgentState = {
        "messages": [HumanMessage(content=prompt)],
        "organization_id": organization_id,
        "user_id": user_id,
        "user_role": user_role,
        "next_agent": None,
        "pending_approvals": [],
        "total_tokens": 0,
        "cost_usd": 0.0,
    }

    from packages.observability.langsmith_client import langsmith_manager
    graph_config = langsmith_manager.get_graph_run_config(
        organization_id=organization_id,
        user_id=user_id,
        user_role=user_role,
        session_id=session_id,
        graph_name="erp_multi_agent",
    )

    with track_llm_usage() as usage:
        try:
            result = await erp_graph.ainvoke(initial_state, config=graph_config)
        except Exception:
            await record_agent_run(
                organization_id, user_id, "erp_multi_agent", prompt, None, usage,
                int((time.time() - start_time) * 1000), status="failed",
            )
            raise
    duration_ms = int((time.time() - start_time) * 1000)

    final_message = result["messages"][-1].content if result["messages"] else "No response generated."
    await record_agent_run(
        organization_id, user_id, "erp_multi_agent", prompt, final_message, usage, duration_ms
    )

    return {
        "response": final_message,
        "tokens_used": usage.total_tokens,
        "cost_usd": usage.cost_usd,
        "latency_ms": duration_ms,
        "routed_to": result.get("next_agent", "general_agent"),
        "tool_calls": [],
    }
