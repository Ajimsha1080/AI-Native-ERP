"""
Tool tasks: run an ERP tool in the background.
"""

import time
from typing import Any, Dict, Optional
from uuid import UUID

from sqlalchemy import select

from apps.worker.runtime import async_task, tenant_session
from packages.database.models import Tool
from packages.tools.erp_tools import AgentToolLayer


@async_task(bind=True, name="tool.execute_tool")
async def execute_tool_task(
    self,
    organization_id: str,
    tool_id: str,
    user_id: Optional[str] = None,
    agent_id: Optional[str] = None,
    inputs: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Run an enabled tool of one tenant. Errors fail the task."""
    async with tenant_session(organization_id) as session:
        tool = (
            await session.execute(
                select(Tool).where(Tool.id == UUID(tool_id), Tool.organization_id == UUID(organization_id))
            )
        ).scalar_one_or_none()
    if tool is None:
        raise ValueError(f"Tool {tool_id} not found")
    if not tool.is_active:
        raise ValueError(f"Tool '{tool.name}' is disabled")

    started = time.perf_counter()
    layer = AgentToolLayer(
        UUID(organization_id),
        user_id=UUID(user_id) if user_id else None,
        agent_id=UUID(agent_id) if agent_id else None,
    )
    output = await layer.run(tool.slug, inputs)
    return {
        "status": "completed",
        "tool_id": tool_id,
        "tool_name": tool.name,
        "output": output,
        "execution_time": round(time.perf_counter() - started, 3),
    }
