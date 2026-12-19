"""The general assistant behind chat and the Command Center: a model that works with the ERP tools."""

from typing import Any, Collection, Dict, List, Optional
from uuid import UUID

from packages.agents.base import BaseAgent
from packages.auth.dependencies import ROLE_HIERARCHY
from packages.tools.erp_tools import READ_TOOLS, WRITE_TOOLS, AgentToolLayer

INSTRUCTIONS = (
    "You are the assistant of a company's ERP system. Answer employees' questions about stock, sales, purchasing and "
    "finance from the tools, and questions about rules and contracts from search_knowledge.\n"
    "- State only figures and facts that a tool returned. If the tools do not give the answer, say what is missing.\n"
    "- Name the currency with every amount. Do not add up amounts in different currencies.\n"
    "- Lists hold at most 200 records. Say so when a list is that long instead of giving a total of it.\n"
    "- Tools that change data only create a request that another person must approve. Use them only when the user clearly "
    "asks for the change and every detail is known; otherwise ask. Say that approval is pending, never that it is done.\n"
    "- Answer briefly, in the language of the question."
)


async def run_assistant(
    prompt: str,
    organization_id: UUID,
    user_id: Optional[UUID],
    user_role: str,
    history: Optional[List[Dict[str, str]]] = None,
    readable_departments: Optional[Collection[str]] = None,
    agent: Optional[Any] = None,
) -> Dict[str, Any]:
    """
    Let a model answer with the tools this person may use. Viewers get no tools that propose changes.

    `agent` is a configured Agent, whose own instructions, model and tools then apply as well.
    """
    may_propose = user_role in ROLE_HIERARCHY and ROLE_HIERARCHY.index(user_role) >= ROLE_HIERARCHY.index("manager")
    allowed = READ_TOOLS | WRITE_TOOLS if may_propose else set(READ_TOOLS)
    if agent is not None:
        allowed &= await AgentToolLayer(organization_id, agent_id=agent.id).allowed_tools()
        runner = BaseAgent(
            name=agent.name,
            role=agent.description or agent.name,
            system_prompt=agent.system_prompt,
            model_name=agent.model_name,
            temperature=agent.model_temperature,
            max_tokens=agent.model_max_tokens,
            max_iterations=agent.max_execution_steps or 5,
        )
    else:
        runner = BaseAgent(name="ERP Assistant", role="ERP operations", system_prompt=INSTRUCTIONS, max_iterations=8)
    tools = AgentToolLayer(
        organization_id, user_id=user_id, agent_id=agent.id if agent is not None else None, allowed_tools=allowed,
        readable_departments=readable_departments,
    )
    return await runner.execute_task(prompt, tools, history=history)
