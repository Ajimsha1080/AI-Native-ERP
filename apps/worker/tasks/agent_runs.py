"""
Task for long-running agent executions.
"""

from typing import Any, Dict, Optional
from uuid import UUID

from sqlalchemy import select

from apps.worker.runtime import async_task, tenant_session
from packages.agents.graph.graph import run_erp_agent
from packages.database.models import User
from packages.rag.access import readable_departments


@async_task(bind=True, name="tasks.run_agent_async")
async def run_agent_async(
    self,
    organization_id: str,
    user_id: str,
    user_role: str,
    prompt: str,
    session_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Runs the agent graph in the worker."""
    async with tenant_session(organization_id) as session:
        dept = (
            await session.execute(
                select(User.department).where(User.id == UUID(user_id), User.organization_id == UUID(organization_id))
            )
        ).scalar_one_or_none()
    departments = readable_departments(user_role, dept)
    return await run_erp_agent(
        organization_id=UUID(organization_id),
        user_id=UUID(user_id),
        user_role=user_role,
        prompt=prompt,
        session_id=session_id,
        readable_departments=departments,
    )
