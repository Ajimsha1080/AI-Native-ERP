"""
Tools API routes with tenant isolation and RBAC.

Manage AI agent tools and their configurations.
"""

import time
from typing import List, Optional, Dict, Any
from uuid import UUID
from datetime import datetime, timezone
from fastapi import APIRouter, Body, Depends, HTTPException, status, Query, Path
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, update, and_, or_, func

from packages.database.models import Agent, AgentTool, Tool
from packages.database.tenant_context import TenantDB, get_tenant_db
from packages.auth.dependencies import CurrentUser, UserTokenPayload, get_current_user, require_min_role
from packages.database.models.tool import ToolCategory, ToolStatus
from packages.erp.validation import ErpValidationError
from packages.tools.erp_tools import ERP_TOOL_SCHEMAS, READ_TOOLS, WRITE_TOOLS, AgentToolLayer, UnknownToolError

from ..schemas.agent import ToolCreate, ToolExecutionRequest, ToolExecutionResponse, ToolResponse, ToolUpdate

router = APIRouter(prefix="/tools", tags=["tools"])


def _utc_now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


@router.get("/builtin")
async def list_builtin_tools(current_user: CurrentUser):
    """The tools this server implements, with the inputs each one takes."""
    return [
        {
            "name": schema["function"]["name"],
            "description": schema["function"]["description"],
            "changes_data": schema["function"]["name"] in WRITE_TOOLS,
            "parameters": schema["function"]["parameters"],
        }
        for schema in ERP_TOOL_SCHEMAS
    ]


@router.get("/", response_model=List[ToolResponse])
async def list_tools(
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=100),
    category: Optional[ToolCategory] = Query(None, description="Filter by category"),
    search: Optional[str] = Query(None, description="Search in name and description"),
    db: AsyncSession = Depends(get_tenant_db),
    current_user: UserTokenPayload = Depends(get_current_user),
):
    """List available tools for current tenant."""
    query = select(Tool).where(Tool.organization_id == current_user.organization_id)
    
    if category:
        query = query.where(Tool.category == category)
    if search:
        search_condition = or_(
            Tool.name.ilike(f"%{search}%"),
            Tool.description.ilike(f"%{search}%")
        )
        query = query.where(search_condition)
    
    query = query.offset(skip).limit(limit)
    result = await db.execute(query)
    return result.scalars().all()


@router.get("/categories", response_model=List[str])
async def get_tool_categories(
    db: AsyncSession = Depends(get_tenant_db),
    current_user: UserTokenPayload = Depends(get_current_user)
):
    """Get all tool categories."""
    result = await db.execute(
        select(Tool.category)
        .where(Tool.organization_id == current_user.organization_id, Tool.category.isnot(None))
        .distinct()
    )
    return [row[0] for row in result.fetchall()]


@router.get("/stats", response_model=Dict[str, Any])
async def get_tool_stats(
    db: AsyncSession = Depends(get_tenant_db),
    current_user: UserTokenPayload = Depends(get_current_user)
):
    """Get tool statistics for current tenant."""
    category_counts = await db.execute(
        select(Tool.category, func.count(Tool.id))
        .where(Tool.organization_id == current_user.organization_id)
        .group_by(Tool.category)
    )
    category_stats = {row[0]: row[1] for row in category_counts.fetchall()}
    
    total_result = await db.execute(
        select(func.count(Tool.id)).where(Tool.organization_id == current_user.organization_id)
    )
    total_count = total_result.scalar() or 0
    
    return {
        "total_count": total_count,
        "category_distribution": category_stats
    }


@router.get("/available/{agent_id}", response_model=List[ToolResponse])
async def get_available_tools_for_agent(
    agent_id: UUID,
    db: AsyncSession = Depends(get_tenant_db),
    current_user: UserTokenPayload = Depends(get_current_user)
):
    """Get tools available for a specific agent."""
    result = await db.execute(
        select(Agent).where(Agent.id == agent_id, Agent.organization_id == current_user.organization_id)
    )
    agent = result.scalar_one_or_none()
    
    if agent is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Agent not found"
        )
    
    assigned = await db.execute(
        select(Tool)
        .join(AgentTool, AgentTool.tool_id == Tool.id)
        .where(
            AgentTool.agent_id == agent_id,
            AgentTool.enabled == True,
            Tool.organization_id == current_user.organization_id
        )
    )
    tools = assigned.scalars().all()
    if not tools:
        all_tools = await db.execute(
            select(Tool).where(Tool.organization_id == current_user.organization_id, Tool.is_active == True)
        )
        tools = all_tools.scalars().all()
    
    return tools


@router.get("/{tool_id}", response_model=ToolResponse)
async def get_tool(
    tool_id: UUID = Path(..., description="Tool ID"),
    db: AsyncSession = Depends(get_tenant_db),
    current_user: UserTokenPayload = Depends(get_current_user)
):
    """Get tool details with configuration."""
    result = await db.execute(
        select(Tool).where(Tool.id == tool_id, Tool.organization_id == current_user.organization_id)
    )
    tool = result.scalar_one_or_none()
    
    if tool is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Tool not found"
        )
    
    return tool


@router.post("/", response_model=ToolResponse, status_code=status.HTTP_201_CREATED)
async def create_tool(
    tool: ToolCreate,
    db: AsyncSession = Depends(get_tenant_db),
    current_user: UserTokenPayload = Depends(require_min_role("manager"))
):
    """Create a new tool (manager or above)."""
    result = await db.execute(
        select(Tool).where(Tool.slug == tool.slug, Tool.organization_id == current_user.organization_id)
    )
    if result.scalar_one_or_none():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Tool with this slug already exists"
        )
    
    tool_data = tool.model_dump()
    tool_data["organization_id"] = current_user.organization_id
    tool_data["created_by_id"] = current_user.id
    tool_data["status"] = ToolStatus.INACTIVE
    db_tool = Tool(**tool_data)
    db.add(db_tool)
    await db.commit()
    await db.refresh(db_tool)
    
    return db_tool


@router.put("/{tool_id}", response_model=ToolResponse)
async def update_tool(
    tool_id: UUID,
    tool_update: ToolUpdate,
    db: AsyncSession = Depends(get_tenant_db),
    current_user: UserTokenPayload = Depends(require_min_role("manager"))
):
    """Update tool (manager or above)."""
    result = await db.execute(
        select(Tool).where(Tool.id == tool_id, Tool.organization_id == current_user.organization_id)
    )
    db_tool = result.scalar_one_or_none()
    
    if db_tool is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Tool not found"
        )
    
    update_data = tool_update.model_dump(exclude_unset=True)
    update_data.pop("organization_id", None)
    for field, value in update_data.items():
        setattr(db_tool, field, value)
    
    await db.commit()
    await db.refresh(db_tool)
    
    return db_tool


@router.delete("/{tool_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_tool(
    tool_id: UUID,
    db: AsyncSession = Depends(get_tenant_db),
    current_user: UserTokenPayload = Depends(require_min_role("manager"))
):
    """Delete tool (manager or above)."""
    result = await db.execute(
        select(Tool).where(Tool.id == tool_id, Tool.organization_id == current_user.organization_id)
    )
    db_tool = result.scalar_one_or_none()
    
    if db_tool is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Tool not found"
        )
    
    agent_tool_result = await db.execute(
        select(AgentTool).where(AgentTool.tool_id == tool_id)
    )
    if agent_tool_result.first():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot delete tool that is being used by agents"
        )
    
    await db.delete(db_tool)
    await db.commit()


@router.post("/{tool_id}/enable", response_model=ToolResponse)
async def enable_tool(
    tool_id: UUID,
    db: AsyncSession = Depends(get_tenant_db),
    current_user: UserTokenPayload = Depends(require_min_role("manager"))
):
    """Enable a tool (manager or above)."""
    result = await db.execute(
        select(Tool).where(Tool.id == tool_id, Tool.organization_id == current_user.organization_id)
    )
    tool = result.scalar_one_or_none()
    
    if tool is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Tool not found"
        )
    
    if tool.slug not in READ_TOOLS | WRITE_TOOLS:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"'{tool.slug}' has no implementation on this server, so it cannot be enabled. "
            f"Available: {', '.join(sorted(READ_TOOLS | WRITE_TOOLS))}",
        )
    tool.is_active = True
    tool.status = ToolStatus.ACTIVE
    await db.commit()
    await db.refresh(tool)
    
    return tool


@router.post("/{tool_id}/disable", response_model=ToolResponse)
async def disable_tool(
    tool_id: UUID,
    db: AsyncSession = Depends(get_tenant_db),
    current_user: UserTokenPayload = Depends(require_min_role("manager"))
):
    """Disable a tool (manager or above)."""
    result = await db.execute(
        select(Tool).where(Tool.id == tool_id, Tool.organization_id == current_user.organization_id)
    )
    tool = result.scalar_one_or_none()
    
    if tool is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Tool not found"
        )
    
    tool.is_active = False
    tool.status = ToolStatus.INACTIVE
    await db.commit()
    await db.refresh(tool)
    
    return tool


@router.post("/{tool_id}/validate", response_model=Dict[str, Any])
async def validate_tool_inputs(
    tool_id: UUID,
    inputs: Dict[str, Any] = Body(default_factory=dict),
    db: AsyncSession = Depends(get_tenant_db),
    current_user: UserTokenPayload = Depends(get_current_user)
):
    """Validate tool inputs against schema. No body means no inputs."""
    result = await db.execute(
        select(Tool).where(Tool.id == tool_id, Tool.organization_id == current_user.organization_id)
    )
    tool = result.scalar_one_or_none()
    
    if tool is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Tool not found"
        )
    
    errors = []
    schema = tool.input_schema or {}
    if isinstance(schema, dict):
        required_fields = schema.get("required", [])
        for rf in required_fields:
            if rf not in inputs or inputs[rf] is None or inputs[rf] == "":
                errors.append(f"Missing required parameter: '{rf}'")

    return {
        "tool_id": str(tool_id),
        "tool_name": tool.name,
        "is_valid": len(errors) == 0,
        "errors": errors
    }


@router.post("/{tool_id}/execute", response_model=ToolExecutionResponse)
async def execute_tool(
    tool_id: UUID,
    request: ToolExecutionRequest,
    db: AsyncSession = Depends(get_tenant_db),
    current_user: UserTokenPayload = Depends(require_min_role("manager"))
):
    """Execute a tool (manager or above)."""
    result = await db.execute(
        select(Tool).where(Tool.id == tool_id, Tool.organization_id == current_user.organization_id)
    )
    tool = result.scalar_one_or_none()
    
    if tool is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Tool not found"
        )
    
    if not tool.is_active:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Tool is disabled")

    start_time = time.time()
    tool_layer = AgentToolLayer(
        current_user.organization_id, user_id=current_user.id, readable_departments=current_user.readable_departments
    )
    try:
        output = await tool_layer.run(tool.slug, request.inputs)
    except UnknownToolError as exc:
        raise HTTPException(status_code=status.HTTP_501_NOT_IMPLEMENTED, detail=str(exc)) from exc
    except ErpValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    pending = isinstance(output, dict) and output.get("status") == "approval_required"
    execution_status = "approval_required" if pending else "success"

    duration = round(time.time() - start_time, 3)

    return {
        "tool_id": tool_id,
        "tool_name": tool.name,
        "status": execution_status,
        "output": output,
        "execution_time": duration,
        "timestamp": datetime.now(timezone.utc)
    }