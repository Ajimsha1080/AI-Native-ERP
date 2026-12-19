"""
Workflow tasks: run a workflow now, set its schedule, and start the ones that are due.
"""

import logging
from datetime import datetime, timezone
from typing import Any, Dict, Optional
from uuid import UUID

from celery.schedules import crontab
from sqlalchemy import select

from apps.worker.runtime import all_organization_ids, async_task, tenant_session
from packages.agents.workflow_runner import run_workflow
from packages.database.models import Workflow, WorkflowStatus
from packages.database.models.base import utc_now
from packages.database.models.workflow import WorkflowTriggerType

logger = logging.getLogger("worker.workflows")


@async_task(bind=True, name="workflow.execute_workflow")
async def execute_workflow_task(
    self,
    organization_id: str,
    workflow_id: str,
    user_id: Optional[str] = None,
    input_data: Optional[Dict[str, Any]] = None,
    trigger_type: str = "manual",
) -> Dict[str, Any]:
    """Run one workflow and store the execution."""
    execution = await run_workflow(
        UUID(organization_id),
        UUID(workflow_id),
        UUID(user_id) if user_id else None,
        input_data,
        trigger_type=trigger_type,
    )
    return {
        "execution_id": str(execution.id),
        "status": execution.status,
        "output": execution.result,
        "error": execution.error_message,
        "execution_time": execution.duration_seconds,
    }


@async_task(bind=True, name="workflow.schedule_workflow")
async def schedule_workflow_task(
    self, organization_id: str, workflow_id: str, schedule_config: Dict[str, Any]
) -> Dict[str, Any]:
    """Store a cron schedule (UTC). `run_due_workflows` starts the workflow from then on."""
    cron = schedule_config.get("cron", "")
    crontab.from_string(cron)  # raises when the expression is invalid
    if schedule_config.get("timezone", "UTC") != "UTC":
        raise ValueError("Schedules are in UTC")
    async with tenant_session(organization_id) as session:
        workflow = (
            await session.execute(
                select(Workflow)
                .where(Workflow.id == UUID(workflow_id), Workflow.organization_id == UUID(organization_id))
                .with_for_update()
            )
        ).scalar_one_or_none()
        if workflow is None:
            raise ValueError(f"Workflow {workflow_id} not found")
        workflow.trigger_type = WorkflowTriggerType.SCHEDULE
        workflow.trigger_config = {"cron": cron, "scheduled_at": utc_now().isoformat()}
        workflow.status = WorkflowStatus.ACTIVE
        workflow.is_active = True
        await session.commit()
    return {"status": "scheduled", "workflow_id": workflow_id, "schedule": {"cron": cron, "timezone": "UTC"}}


def _is_due(trigger_config: Dict[str, Any]) -> bool:
    """Whether the cron time after the last start (or after scheduling) has passed."""
    since = datetime.fromisoformat(trigger_config.get("last_started_at") or trigger_config["scheduled_at"])
    if since.tzinfo is None:
        since = since.replace(tzinfo=timezone.utc)
    schedule = crontab.from_string(trigger_config["cron"])
    return schedule.remaining_estimate(since).total_seconds() <= 0


@async_task(bind=True, name="workflow.run_due_workflows")
async def run_due_workflows_task(self) -> Dict[str, Any]:
    """Queue every active scheduled workflow whose time has come. Runs once a minute."""
    started = 0
    for organization_id in await all_organization_ids():
        async with tenant_session(organization_id) as session:
            workflows = (
                await session.execute(
                    select(Workflow)
                    .where(
                        Workflow.organization_id == organization_id,
                        Workflow.trigger_type == WorkflowTriggerType.SCHEDULE,
                        Workflow.status == WorkflowStatus.ACTIVE,
                        Workflow.is_active == True,  # noqa: E712
                    )
                    .with_for_update(skip_locked=True)
                )
            ).scalars().all()
            due = []
            for workflow in workflows:
                try:
                    if not _is_due(workflow.trigger_config or {}):
                        continue
                except (KeyError, ValueError):
                    logger.error("Workflow %s has an invalid schedule", workflow.id)
                    continue
                workflow.trigger_config = {**workflow.trigger_config, "last_started_at": utc_now().isoformat()}
                due.append((str(workflow.id), str(workflow.created_by_id) if workflow.created_by_id else None))
            # Committed before queueing: a crash in between skips one run instead of repeating it
            await session.commit()
        for workflow_id, user_id in due:
            execute_workflow_task.delay(str(organization_id), workflow_id, user_id, None, "schedule")
            started += 1
    return {"status": "completed", "workflows_started": started}
