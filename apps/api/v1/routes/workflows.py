"""
Workflows API routes with TenantDB RLS and CurrentUser.
"""
import re
from typing import Annotated, Any, Dict, List, Optional
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import or_, select

from packages.agents.workflow_runner import (
    WorkflowNotFoundError, WorkflowNotRunnableError, run_workflow, validate_steps
)
from packages.auth.dependencies import CurrentUser, UserTokenPayload, require_min_role
from packages.database.models import Workflow, WorkflowExecution, WorkflowStatus
from packages.database.models.base import utc_now
from packages.database.models.workflow import WorkflowTriggerType
from packages.database.tenant_context import TenantDB
from packages.erp.validation import ErpValidationError
from packages.schemas.workflows import (
    WorkflowCreate, WorkflowExecutionRequest, WorkflowExecutionResponse, WorkflowResponse,
    WorkflowStepInput, WorkflowUpdate
)

router = APIRouter(prefix="/workflows", tags=["workflows"])

Manager = Annotated[UserTokenPayload, Depends(require_min_role("manager"))]


def _definition(steps: Optional[List[WorkflowStepInput]]) -> Optional[Dict[str, Any]]:
    if steps is None:
        return None
    definition = {"steps": [step.model_dump(exclude_none=True) for step in steps]}
    validate_steps(definition)
    return definition


def _apply_cron(workflow: Workflow, cron: Optional[str]) -> None:
    if not cron:
        workflow.trigger_type = WorkflowTriggerType.MANUAL
        workflow.trigger_config = None
        return
    from celery.schedules import crontab

    try:
        crontab.from_string(cron)
    except Exception:
        raise ErpValidationError(f"'{cron}' is not a valid cron expression.") from None
    workflow.trigger_type = WorkflowTriggerType.SCHEDULE
    workflow.trigger_config = {"cron": cron, "scheduled_at": utc_now().isoformat()}


async def _get(db: TenantDB, workflow_id: UUID, organization_id: UUID) -> Workflow:
    workflow = (
        await db.execute(
            select(Workflow).where(Workflow.id == workflow_id, Workflow.organization_id == organization_id)
        )
    ).scalar_one_or_none()
    if workflow is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workflow not found")
    return workflow


@router.get("", response_model=List[WorkflowResponse])
async def list_workflows(
    current_user: CurrentUser,
    db: TenantDB,
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=100),
    category: Optional[str] = Query(None, description="Filter by category"),
    search: Optional[str] = Query(None, description="Search in name and description"),
    workflow_status: Optional[WorkflowStatus] = Query(None, alias="status", description="Filter by status"),
):
    """List workflows of the current tenant, newest first."""
    query = select(Workflow).where(Workflow.organization_id == current_user.org_id)
    if category:
        query = query.where(Workflow.category == category)
    if search:
        query = query.where(
            or_(
                Workflow.name.icontains(search, autoescape=True),
                Workflow.description.icontains(search, autoescape=True),
            )
        )
    if workflow_status:
        query = query.where(Workflow.status == workflow_status)
    result = await db.execute(query.order_by(Workflow.created_at.desc()).offset(skip).limit(limit))
    return result.scalars().all()


@router.get("/{workflow_id}", response_model=WorkflowResponse)
async def get_workflow(workflow_id: UUID, current_user: CurrentUser, db: TenantDB):
    """Get workflow details."""
    return await _get(db, workflow_id, current_user.org_id)


@router.post("", response_model=WorkflowResponse, status_code=status.HTTP_201_CREATED)
async def create_workflow(body: WorkflowCreate, current_user: Manager, db: TenantDB):
    """Create a workflow. It is active at once."""
    slug = re.sub(r"[^a-z0-9]+", "-", body.name.lower()).strip("-")[:80] or "workflow"
    workflow = Workflow(
        organization_id=current_user.org_id,
        name=body.name.strip(),
        slug=f"{slug}-{uuid4().hex[:8]}",
        description=body.description,
        category=body.category,
        definition=_definition(body.steps),
        status=WorkflowStatus.ACTIVE,
        is_active=True,
        created_by_id=current_user.user_id,
    )
    _apply_cron(workflow, body.cron)
    db.add(workflow)
    await db.commit()
    return workflow


@router.put("/{workflow_id}", response_model=WorkflowResponse)
async def update_workflow(workflow_id: UUID, body: WorkflowUpdate, current_user: Manager, db: TenantDB):
    """Change a workflow, pause it or activate it."""
    workflow = await _get(db, workflow_id, current_user.org_id)
    changed = body.model_fields_set
    for field in ("name", "description", "category"):
        if field in changed and not (field == "name" and body.name is None):
            setattr(workflow, field, getattr(body, field))
    if "steps" in changed:
        workflow.definition = _definition(body.steps)
    if "cron" in changed:
        _apply_cron(workflow, body.cron)
    if body.status is not None:
        workflow.status = body.status
        workflow.is_active = body.status == WorkflowStatus.ACTIVE
    await db.commit()
    await db.refresh(workflow)
    return workflow


@router.delete("/{workflow_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_workflow(workflow_id: UUID, current_user: Manager, db: TenantDB):
    """Delete a workflow and its history."""
    await db.delete(await _get(db, workflow_id, current_user.org_id))
    await db.commit()


@router.post("/{workflow_id}/execute", response_model=WorkflowExecutionResponse)
async def execute_workflow(
    workflow_id: UUID, request: WorkflowExecutionRequest, current_user: Manager, db: TenantDB
):
    """Run a workflow now and return the outcome. A failed run is returned with status "failed"."""
    try:
        return await run_workflow(current_user.org_id, workflow_id, current_user.user_id, request.input_data)
    except WorkflowNotFoundError:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workflow not found") from None
    except WorkflowNotRunnableError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from None


@router.get("/{workflow_id}/executions", response_model=List[WorkflowExecutionResponse])
async def list_executions(
    workflow_id: UUID,
    current_user: CurrentUser,
    db: TenantDB,
    skip: int = Query(0, ge=0),
    limit: int = Query(20, ge=1, le=100),
):
    """Runs of one workflow, newest first."""
    await _get(db, workflow_id, current_user.org_id)
    result = await db.execute(
        select(WorkflowExecution)
        .where(WorkflowExecution.workflow_id == workflow_id)
        .order_by(WorkflowExecution.started_at.desc())
        .offset(skip)
        .limit(limit)
    )
    return result.scalars().all()
