"""Agent routes with RBAC and tenant isolation."""

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import delete, func, select, update
from typing import List, Optional
from uuid import UUID
from datetime import datetime, timezone

from packages.agents.base import AgentUnavailableError, BaseAgent
from packages.billing.plan_limits import PlanLimitEnforcer
from packages.billing.usage import LLMUsage
from packages.database.models import (
    Agent, AgentExecution, AgentExecutionStatus, AgentStatus, AgentTool, AgentType,
    AuditEvent, AuditEventType, BusinessUnit, Tool, Workspace
)
from packages.erp.validation import require_in_tenant
from packages.database.models.tool import ToolCategory, ToolPermissionLevel, ToolStatus
from packages.tools.erp_tools import ERP_TOOL_SCHEMAS, READ_TOOLS, WRITE_TOOLS, AgentToolLayer
from packages.database.tenant_context import TenantDB, get_tenant_db
from packages.auth.dependencies import CurrentUser, UserTokenPayload, get_current_user, require_min_role
from ..schemas.agent import (
    AgentCreate, AgentUpdate, AgentResponse,
    AgentCreateResponse, AgentExecutionCreate, AgentExecutionResponse,
    AgentToolPermission, AgentToolsUpdate,
)
from ..schemas.base import PaginatedResponse

router = APIRouter(prefix="/agents", tags=["Agents"])


def _utc_now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


@router.get("", response_model=PaginatedResponse[AgentResponse])
async def list_agents(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    workspace_id: Optional[UUID] = None,
    business_unit_id: Optional[UUID] = None,
    type: Optional[AgentType] = None,
    status: Optional[AgentStatus] = None,
    db: AsyncSession = Depends(get_tenant_db),
    current_user: UserTokenPayload = Depends(get_current_user)
):
    """List agents for current tenant organization."""
    query = select(Agent).where(Agent.organization_id == current_user.organization_id)

    if workspace_id:
        query = query.where(Agent.workspace_id == workspace_id)
    if business_unit_id:
        query = query.where(Agent.business_unit_id == business_unit_id)
    if type:
        query = query.where(Agent.type == type)
    if status:
        query = query.where(Agent.status == status)

    count_query = select(func.count(Agent.id)).where(Agent.organization_id == current_user.organization_id)
    if workspace_id:
        count_query = count_query.where(Agent.workspace_id == workspace_id)
    if business_unit_id:
        count_query = count_query.where(Agent.business_unit_id == business_unit_id)
    if type:
        count_query = count_query.where(Agent.type == type)
    if status:
        count_query = count_query.where(Agent.status == status)

    total_result = await db.execute(count_query)
    total = total_result.scalar() or 0

    offset = (page - 1) * page_size
    query = query.order_by(Agent.name, Agent.id).offset(offset).limit(page_size)

    result = await db.execute(query)
    agents = result.scalars().all()

    return {
        "items": agents,
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": (total + page_size - 1) // page_size if page_size > 0 else 1
    }


@router.get("/types", response_model=List[str])
async def list_agent_types(
    db: AsyncSession = Depends(get_tenant_db),
    current_user: UserTokenPayload = Depends(get_current_user)
):
    """List all agent types for current organization."""
    result = await db.execute(
        select(Agent.type).where(Agent.organization_id == current_user.organization_id).distinct()
    )
    types = result.scalars().all()
    return list(types)


@router.get("/{agent_id}", response_model=AgentResponse)
async def get_agent(
    agent_id: str,
    db: AsyncSession = Depends(get_tenant_db),
    current_user: UserTokenPayload = Depends(get_current_user)
):
    """Get agent by ID within current tenant organization."""
    try:
        agent_uuid = UUID(agent_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid agent UUID")

    result = await db.execute(
        select(Agent).where(
            Agent.id == agent_uuid,
            Agent.organization_id == current_user.organization_id
        )
    )
    agent = result.scalar_one_or_none()

    if not agent:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Agent not found"
        )

    return agent


@router.post("", response_model=AgentCreateResponse, status_code=status.HTTP_201_CREATED)
async def create_agent(
    agent_data: AgentCreate,
    db: AsyncSession = Depends(get_tenant_db),
    current_user: UserTokenPayload = Depends(require_min_role("manager"))
):
    """Create a new agent (manager or above)."""
    # Enforce organization_id from current tenant
    org_id = current_user.organization_id

    result = await db.execute(
        select(Agent).where(
            Agent.organization_id == org_id,
            Agent.slug == agent_data.slug
        )
    )
    existing = result.scalar_one_or_none()

    if existing:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Agent with this name/slug already exists"
        )

    if agent_data.workspace_id:
        await require_in_tenant(db, Workspace, org_id, [agent_data.workspace_id], "Workspace")
    if agent_data.business_unit_id:
        await require_in_tenant(db, BusinessUnit, org_id, [agent_data.business_unit_id], "Business unit")

    agent = Agent(
        name=agent_data.name,
        slug=agent_data.slug,
        description=agent_data.description,
        display_name=agent_data.display_name,
        icon=agent_data.icon,
        type=agent_data.type,
        organization_id=org_id,
        workspace_id=agent_data.workspace_id,
        business_unit_id=agent_data.business_unit_id,
        model_provider=agent_data.model_provider,
        model_name=agent_data.model_name,
        model_temperature=agent_data.model_temperature,
        model_max_tokens=agent_data.model_max_tokens,
        system_prompt=agent_data.system_prompt,
        requires_approval=agent_data.requires_approval,
        approval_threshold=agent_data.approval_threshold,
        status="draft",
        created_by_id=current_user.id
    )

    db.add(agent)
    await db.commit()
    await db.refresh(agent)

    return {
        "id": agent.id,
        "agent": agent
    }


@router.put("/{agent_id}", response_model=AgentResponse)
async def update_agent(
    agent_id: str,
    agent_data: AgentUpdate,
    db: AsyncSession = Depends(get_tenant_db),
    current_user: UserTokenPayload = Depends(require_min_role("manager"))
):
    """Update agent (manager or above)."""
    try:
        agent_uuid = UUID(agent_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid agent UUID")

    result = await db.execute(
        select(Agent).where(
            Agent.id == agent_uuid,
            Agent.organization_id == current_user.organization_id
        )
    )
    agent = result.scalar_one_or_none()

    if not agent:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Agent not found"
        )

    update_data = agent_data.model_dump(exclude_unset=True)
    # Disallow tampering with organization_id
    update_data.pop("organization_id", None)

    for field, value in update_data.items():
        setattr(agent, field, value)
    if "status" in update_data:
        agent.is_active = agent.status == AgentStatus.ACTIVE

    agent.updated_at = _utc_now()

    await db.commit()
    await db.refresh(agent)

    return agent


async def _tenant_agent(db: AsyncSession, agent_id: UUID, organization_id: UUID) -> Agent:
    agent = (
        await db.execute(select(Agent).where(Agent.id == agent_id, Agent.organization_id == organization_id))
    ).scalar_one_or_none()
    if agent is None:
        raise HTTPException(status_code=404, detail="Agent not found")
    return agent


async def _agent_tools(organization_id: UUID, agent_id: UUID) -> List[AgentToolPermission]:
    """Every built-in tool, and whether this agent may use it."""
    allowed = await AgentToolLayer(organization_id, agent_id=agent_id).allowed_tools()
    return [
        AgentToolPermission(
            name=schema["function"]["name"],
            description=schema["function"]["description"],
            changes_data=schema["function"]["name"] in WRITE_TOOLS,
            allowed=schema["function"]["name"] in allowed,
        )
        for schema in ERP_TOOL_SCHEMAS
    ]


@router.get("/{agent_id}/tools", response_model=List[AgentToolPermission])
async def get_agent_tools(agent_id: UUID, db: TenantDB, current_user: CurrentUser):
    """The tools this agent may use. Until tools are assigned, an agent may only read."""
    await _tenant_agent(db, agent_id, current_user.org_id)
    return await _agent_tools(current_user.org_id, agent_id)


@router.put("/{agent_id}/tools", response_model=List[AgentToolPermission])
async def set_agent_tools(
    agent_id: UUID,
    body: AgentToolsUpdate,
    db: TenantDB,
    current_user: UserTokenPayload = Depends(require_min_role("admin")),
):
    """
    Replace the tools this agent may use (admin or above).

    Tools that change data only let the agent propose the change; a person still approves it.
    A tool that was disabled or limited to reading under /tools stays so for every agent.
    """
    agent = await _tenant_agent(db, agent_id, current_user.org_id)
    wanted = set(body.tools)
    unknown = wanted - READ_TOOLS - WRITE_TOOLS
    if unknown:
        raise HTTPException(status_code=422, detail=f"Unknown tools: {', '.join(sorted(unknown))}")

    existing = {
        tool.slug: tool
        for tool in (await db.execute(select(Tool).where(Tool.organization_id == current_user.org_id))).scalars()
    }
    await db.execute(delete(AgentTool).where(AgentTool.agent_id == agent.id))
    for schema in ERP_TOOL_SCHEMAS:
        slug = schema["function"]["name"]
        tool = existing.get(slug)
        if tool is None:
            tool = Tool(
                organization_id=current_user.org_id,
                name=slug.replace("_", " ").capitalize(),
                slug=slug,
                description=schema["function"]["description"],
                category=ToolCategory.ERP,
                implementation_type="internal",
                permission_level=ToolPermissionLevel.WRITE if slug in WRITE_TOOLS else ToolPermissionLevel.READ,
                requires_approval=slug in WRITE_TOOLS,
                status=ToolStatus.ACTIVE,
                is_active=True,
                created_by_id=current_user.user_id,
            )
            db.add(tool)
            await db.flush()
        # Tools that are not allowed are stored too: an agent without any rows gets the read tools
        db.add(AgentTool(agent_id=agent.id, tool_id=tool.id, enabled=slug in wanted))
    db.add(
        AuditEvent(
            organization_id=current_user.org_id,
            user_id=current_user.user_id,
            user_email=current_user.email,
            user_role=current_user.role,
            event_type=AuditEventType.AGENT_UPDATE,
            event_name="Agent permissions changed",
            description=f"{agent.name}: {', '.join(sorted(wanted)) or 'no tools'}",
            result="success",
        )
    )
    await db.commit()
    return await _agent_tools(current_user.org_id, agent_id)


@router.delete("/{agent_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_agent(
    agent_id: str,
    db: AsyncSession = Depends(get_tenant_db),
    current_user: UserTokenPayload = Depends(require_min_role("manager"))
):
    """Delete agent (manager or above)."""
    try:
        agent_uuid = UUID(agent_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid agent UUID")

    result = await db.execute(
        select(Agent).where(
            Agent.id == agent_uuid,
            Agent.organization_id == current_user.organization_id
        )
    )
    agent = result.scalar_one_or_none()

    if not agent:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Agent not found"
        )

    await db.delete(agent)
    await db.commit()

    return None


@router.post("/{agent_id}/execute", response_model=AgentExecutionResponse)
async def execute_agent(
    agent_id: str,
    execution_data: AgentExecutionCreate,
    db: AsyncSession = Depends(get_tenant_db),
    current_user: UserTokenPayload = Depends(require_min_role("manager"))
):
    """Execute agent (manager or above)."""
    try:
        agent_uuid = UUID(agent_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid agent UUID")

    result = await db.execute(
        select(Agent).where(
            Agent.id == agent_uuid,
            Agent.organization_id == current_user.organization_id
        )
    )
    agent = result.scalar_one_or_none()

    if not agent:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Agent not found"
        )

    if agent.status in (AgentStatus.PAUSED, AgentStatus.ARCHIVED):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"Agent is {agent.status.value}")

    from packages.billing.usage import finalize_reservation

    org_id = current_user.organization_id
    est_tokens = PlanLimitEnforcer.estimate_reservation_tokens(
        execution_data.prompt,
        max_output_tokens=min(agent.model_max_tokens or 1024, 1024),
        max_rounds=min(agent.max_execution_steps or 1, 2),
    )
    reservation_id = await PlanLimitEnforcer.reserve_tokens(
        db,
        org_id,
        tokens_requested=est_tokens,
        user_id=current_user.id,
        graph_name=f"agent:{agent.slug}",
        prompt=execution_data.prompt,
    )

    execution = AgentExecution(
        agent_id=agent_uuid,
        user_id=current_user.id,
        status=AgentExecutionStatus.RUNNING,
        prompt=execution_data.prompt,
        prompt_model=agent.model_name,
        parameters=execution_data.parameters,
        context=execution_data.context,
        started_at=_utc_now(),
    )
    db.add(execution)
    await db.commit()

    runner = BaseAgent(
        name=agent.name,
        role=agent.description or agent.name,
        system_prompt=agent.system_prompt,
        model_name=agent.model_name,
        temperature=agent.model_temperature,
        max_tokens=agent.model_max_tokens,
        max_iterations=agent.max_execution_steps or 5,
    )
    tools = AgentToolLayer(
        org_id, user_id=current_user.id, agent_id=agent_uuid, readable_departments=current_user.readable_departments
    )
    usage = LLMUsage()
    final_status = "failed"
    final_output = None
    elapsed = 0.0
    try:
        result = await runner.execute_task(execution_data.prompt, tools, context=execution_data.context)
        usage = result["usage"] or usage
        blocked = result["status"] == "blocked"
        execution.status = AgentExecutionStatus.FAILED if blocked else AgentExecutionStatus.COMPLETED
        execution.output = None if blocked else result["output"]
        execution.error_message = result["output"] if blocked else None
        execution.execution_steps = result["tool_calls"]
        execution.tools_used = sorted({call["tool"] for call in result["tool_calls"]})
        final_status = execution.status.value
        final_output = execution.output
    except AgentUnavailableError as exc:
        usage = getattr(exc, "usage", usage)
        execution.status = AgentExecutionStatus.FAILED
        execution.error_message = str(exc)
        final_status = "failed"
    finally:
        execution.completed_at = _utc_now()
        elapsed = (execution.completed_at - execution.started_at).total_seconds()
        await finalize_reservation(
            org_id,
            reservation_id,
            usage,
            prompt=execution_data.prompt,
            response=final_output,
            latency_ms=int(elapsed * 1000),
            status=final_status,
        )

    execution.prompt_tokens = usage.input_tokens
    execution.output_tokens = usage.output_tokens
    execution.duration_seconds = round(elapsed)
    succeeded = execution.status == AgentExecutionStatus.COMPLETED

    # Counters are updated in SQL so parallel runs do not overwrite each other
    await db.execute(
        update(Agent)
        .where(Agent.id == agent_uuid)
        .values(
            total_executions=Agent.total_executions + 1,
            successful_executions=Agent.successful_executions + int(succeeded),
            failed_executions=Agent.failed_executions + int(not succeeded),
            success_rate=(Agent.successful_executions + int(succeeded)) * 1.0 / (Agent.total_executions + 1),
            average_latency_seconds=(Agent.average_latency_seconds * Agent.total_executions + elapsed)
            / (Agent.total_executions + 1),
            total_tokens_used=Agent.total_tokens_used + usage.total_tokens,
            total_cost=Agent.total_cost + usage.cost_usd,
        )
        .execution_options(synchronize_session=False)
    )
    await db.commit()
    await db.refresh(execution)
    return execution


@router.get("/{agent_id}/executions", response_model=PaginatedResponse[AgentExecutionResponse])
async def list_agent_executions(
    agent_id: str,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    status: Optional[AgentExecutionStatus] = None,
    db: AsyncSession = Depends(get_tenant_db),
    current_user: UserTokenPayload = Depends(get_current_user)
):
    """List agent executions."""
    try:
        agent_uuid = UUID(agent_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid agent UUID")

    # Verify agent belongs to current tenant
    agent_res = await db.execute(
        select(Agent.id).where(Agent.id == agent_uuid, Agent.organization_id == current_user.organization_id)
    )
    if not agent_res.scalar_one_or_none():
        raise HTTPException(status_code=404, detail="Agent not found")

    query = select(AgentExecution).where(
        AgentExecution.agent_id == agent_uuid)

    if status:
        query = query.where(AgentExecution.status == status)

    count_query = select(func.count(AgentExecution.id)).where(
        AgentExecution.agent_id == agent_uuid)
    if status:
        count_query = count_query.where(AgentExecution.status == status)

    total_result = await db.execute(count_query)
    total = total_result.scalar() or 0

    offset = (page - 1) * page_size
    query = query.order_by(AgentExecution.started_at.desc(), AgentExecution.id).offset(offset).limit(page_size)

    result = await db.execute(query)
    executions = result.scalars().all()

    return {
        "items": executions,
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": (total + page_size - 1) // page_size if page_size > 0 else 1
    }


@router.get("/observability/status")
async def get_agent_observability_status(
    current_user: CurrentUser,
):
    """Returns LangSmith agent tracing status and observability metrics."""
    from packages.observability.langsmith_client import langsmith_manager
    return langsmith_manager.test_connection()

