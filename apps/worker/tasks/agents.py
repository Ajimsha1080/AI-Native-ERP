"""
Agent tasks: run an agent and change its instructions. Documents are added through the knowledge API.
"""

import logging
import time
from typing import Any, Dict, Optional
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.worker.runtime import async_task, tenant_session
from packages.agents.graph.graph import run_erp_agent
from packages.database.models import Agent, User
from packages.rag.access import readable_departments

logger = logging.getLogger("worker.agents")


async def _get_agent(session: AsyncSession, organization_id: str, agent_id: str, lock: bool = False) -> Agent:
    query = select(Agent).where(Agent.id == UUID(agent_id), Agent.organization_id == UUID(organization_id))
    if lock:
        query = query.with_for_update()
    agent = (await session.execute(query)).scalar_one_or_none()
    if agent is None:
        raise ValueError(f"Agent {agent_id} not found")
    return agent


@async_task(bind=True, name="agent.execute_agent")
async def execute_agent_task(
    self,
    organization_id: str,
    agent_id: str,
    user_id: str,
    user_role: str,
    input_data: Dict[str, Any],
) -> Dict[str, Any]:
    """Run the ERP agent graph for one tenant. Errors fail the task."""
    prompt = input_data.get("prompt") or input_data.get("task")
    if not prompt:
        raise ValueError("input_data needs a prompt")
    async with tenant_session(organization_id) as session:
        agent = await _get_agent(session, organization_id, agent_id)
        dept = (
            await session.execute(
                select(User.department).where(User.id == UUID(user_id), User.organization_id == UUID(organization_id))
            )
        ).scalar_one_or_none()
    departments = readable_departments(user_role, dept)

    started = time.perf_counter()
    if str(getattr(agent.status, "value", agent.status)) != "active":
        raise ValueError(f"Agent {agent.name} is not active")
    result = await run_erp_agent(
        agent=agent,
        organization_id=UUID(organization_id),
        user_id=UUID(user_id),
        user_role=user_role,
        prompt=prompt,
        session_id=input_data.get("session_id") or f"worker-{uuid4().hex[:8]}",
        readable_departments=departments,
    )
    return {
        "status": "completed",
        "agent_id": agent_id,
        "agent_name": agent.name,
        "user_id": user_id,
        "result": result["response"],
        "tokens_used": result["tokens_used"],
        "cost_usd": result["cost_usd"],
        "routed_to": result["routed_to"],
        "execution_time": round(time.perf_counter() - started, 3),
    }


@async_task(bind=True, name="agent.train_agent")
async def train_agent_task(
    self, organization_id: str, agent_id: str, training_data: Dict[str, Any]
) -> Dict[str, Any]:
    """Store instructions and examples in the agent's configuration. No model is trained."""
    async with tenant_session(organization_id) as session:
        agent = await _get_agent(session, organization_id, agent_id, lock=True)
        config = dict(agent.config or {})
        if training_data.get("system_prompt"):
            config["system_prompt"] = training_data["system_prompt"]
            agent.system_prompt = training_data["system_prompt"]
        if training_data.get("examples"):
            config["few_shot_examples"] = training_data["examples"]
        agent.config = config
        await session.commit()
    return {"status": "completed", "agent_id": agent_id, "updated_config_keys": list(config)}


@async_task(bind=True, name="agent.optimize_agent_performance")
async def optimize_agent_performance_task(
    self, organization_id: str, agent_id: str, performance_metrics: Dict[str, Any]
) -> Dict[str, Any]:
    """Lower the token limit or temperature of an agent in response to reported problems."""
    async with tenant_session(organization_id) as session:
        agent = await _get_agent(session, organization_id, agent_id, lock=True)
        config: Dict[str, Optional[Any]] = dict(agent.config or {})
        if performance_metrics.get("high_latency"):
            agent.model_max_tokens = config["max_tokens"] = min(agent.model_max_tokens or 1000, 1000)
        if performance_metrics.get("hallucination_detected"):
            agent.model_temperature = config["temperature"] = 0.1
        agent.config = config
        await session.commit()
    return {"status": "completed", "agent_id": agent_id, "new_settings": config}
