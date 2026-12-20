"""
Runs workflows for the API and the background worker.

A workflow is a list of steps. A step either calls one ERP tool or gives a task to an AI
agent. Steps run in order and the run stops at the first step that fails. Steps that change
data only create requests for approval (see packages.tools.erp_tools).
"""

import logging
import time
from typing import Any, Dict, List, Optional
from uuid import UUID

from sqlalchemy import select, update

from packages.agents.base import AgentUnavailableError, BaseAgent
from packages.billing.plan_limits import PlanLimitEnforcer, PlanLimitExceededError
from packages.database.core import AsyncSessionLocal
from packages.database.models import Workflow, WorkflowExecution, WorkflowStatus
from packages.database.models.base import utc_now
from packages.database.tenant_context import set_tenant_context
from packages.erp.validation import ErpValidationError
from packages.tools.erp_tools import READ_TOOLS, WRITE_TOOLS, AgentToolLayer

logger = logging.getLogger("workflow.runner")

# Steps of a workflow that has no definition of its own, by category
_DEFAULT_STEPS: Dict[str, List[Dict[str, Any]]] = {
    "inventory": [{"name": "inventory", "tool": "get_inventory"}],
    "warehouse": [{"name": "inventory", "tool": "get_inventory"}],
    "finance": [
        {"name": "revenue", "tool": "check_revenue"},
        {"name": "pending_invoices", "tool": "check_pending_invoices"},
    ],
    "accounting": [
        {"name": "revenue", "tool": "check_revenue"},
        {"name": "pending_invoices", "tool": "check_pending_invoices"},
    ],
    "procurement": [{"name": "vendors", "tool": "list_vendors"}],
    "sales": [
        {"name": "customers", "tool": "get_customers"},
        {"name": "pending_invoices", "tool": "check_pending_invoices"},
    ],
}


class WorkflowNotFoundError(LookupError):
    """The workflow does not exist in this organization."""


class WorkflowNotRunnableError(RuntimeError):
    """The workflow is paused or archived."""


def validate_steps(definition: Optional[Dict[str, Any]]) -> None:
    """Raise ErpValidationError unless every step names a known tool or an agent prompt."""
    if definition is None:
        return
    steps = definition.get("steps")
    if not isinstance(steps, list) or not steps:
        raise ErpValidationError("A workflow definition needs a non-empty list of steps.")
    names = set()
    for number, step in enumerate(steps, 1):
        if not isinstance(step, dict) or not step.get("name"):
            raise ErpValidationError(f"Step {number} needs a name.")
        if step["name"] in names:
            raise ErpValidationError(f"Step name '{step['name']}' is used twice.")
        names.add(step["name"])
        tool, prompt = step.get("tool"), step.get("prompt")
        if bool(tool) == bool(prompt):
            raise ErpValidationError(f"Step '{step['name']}' needs either a tool or a prompt.")
        if tool and tool not in READ_TOOLS | WRITE_TOOLS:
            raise ErpValidationError(
                f"Step '{step['name']}' uses unknown tool '{tool}'. "
                f"Available: {', '.join(sorted(READ_TOOLS | WRITE_TOOLS))}."
            )


def _steps_for(workflow: Workflow, inputs: Dict[str, Any]) -> List[Dict[str, Any]]:
    if workflow.definition:
        validate_steps(workflow.definition)
        return workflow.definition["steps"]
    default = _DEFAULT_STEPS.get((workflow.category or "").lower())
    if default:
        return default
    prompt = inputs.get("prompt") or workflow.description
    if not prompt:
        raise ErpValidationError("This workflow has no steps. Add steps, or pass a prompt.")
    return [{"name": "agent_output", "prompt": prompt}]


async def run_workflow(
    organization_id: UUID,
    workflow_id: UUID,
    user_id: Optional[UUID],
    inputs: Optional[Dict[str, Any]] = None,
    trigger_type: str = "manual",
) -> WorkflowExecution:
    """Run all steps and return the stored execution, whose status is "completed" or "failed"."""
    inputs = dict(inputs or {})
    async with AsyncSessionLocal() as session:
        await set_tenant_context(session, organization_id)
        workflow = (
            await session.execute(
                select(Workflow).where(Workflow.id == workflow_id, Workflow.organization_id == organization_id)
            )
        ).scalar_one_or_none()
        if workflow is None:
            raise WorkflowNotFoundError(f"Workflow {workflow_id} not found")
        if workflow.status in (WorkflowStatus.PAUSED, WorkflowStatus.ARCHIVED):
            raise WorkflowNotRunnableError(f"Workflow is {workflow.status.value}")

        execution = WorkflowExecution(
            workflow_id=workflow.id,
            triggered_by_id=user_id,
            trigger_type=trigger_type,
            trigger_data=inputs,
            status="running",
            started_at=utc_now(),
        )
        session.add(execution)
        await session.commit()

        started = time.perf_counter()
        logs: List[Dict[str, Any]] = []
        results: Dict[str, Any] = {}
        error: Optional[str] = None
        steps: List[Dict[str, Any]] = []
        tools = AgentToolLayer(organization_id, user_id=user_id)
        try:
            steps = _steps_for(workflow, inputs)
            for step in steps:
                logs.append({"step": step["name"], "status": "running", "started_at": utc_now().isoformat()})
                if step.get("tool"):
                    arguments = {**(step.get("inputs") or {}), **inputs}
                    results[step["name"]] = await tools.run(step["tool"], arguments)
                else:
                    results[step["name"]] = await _run_agent_step(workflow, step, tools, session, inputs)
                logs[-1].update(status="completed", completed_at=utc_now().isoformat())
        except (ErpValidationError, PermissionError, AgentUnavailableError) as exc:
            error = str(exc)
        except PlanLimitExceededError as exc:
            error = str(exc.detail)
        except Exception:
            logger.exception("Workflow %s failed", workflow_id)
            error = "The step failed because of an internal error."

        duration = time.perf_counter() - started
        completed = len(results)
        if error is not None and logs:
            logs[-1].update(status="failed", error=error, completed_at=utc_now().isoformat())
        execution.status = "failed" if error else "completed"
        execution.error_message = error
        execution.completed_at = utc_now()
        execution.duration_seconds = round(duration)
        execution.result = {"workflow_name": workflow.name, "results": results}
        execution.step_logs = logs
        execution.total_steps = len(steps)
        execution.steps_completed = completed
        execution.steps_failed = int(bool(error))
        execution.steps_skipped = max(0, len(steps) - completed - int(bool(error)))
        execution.progress_percentage = round(100 * completed / len(steps)) if steps else 0
        await session.execute(
            update(Workflow)
            .where(Workflow.id == workflow.id)
            .values(
                total_executions=Workflow.total_executions + 1,
                successful_executions=Workflow.successful_executions + int(not error),
                failed_executions=Workflow.failed_executions + int(bool(error)),
                average_duration_seconds=(Workflow.average_duration_seconds * Workflow.total_executions + duration)
                / (Workflow.total_executions + 1),
                last_execution_at=execution.completed_at,
                last_execution_result=execution.status,
            )
            .execution_options(synchronize_session=False)
        )
        await session.commit()
        return execution


async def _run_agent_step(
    workflow: Workflow, step: Dict[str, Any], tools: AgentToolLayer, session: Any, inputs: Dict[str, Any]
) -> Dict[str, Any]:
    from packages.billing.usage import LLMUsage, finalize_reservation

    est_tokens = PlanLimitEnforcer.estimate_reservation_tokens(step["prompt"], max_output_tokens=1024, max_rounds=2)
    reservation_id = await PlanLimitEnforcer.reserve_tokens(
        session,
        tools.organization_id,
        tokens_requested=est_tokens,
        user_id=tools.user_id,
        graph_name=f"workflow:{workflow.slug}",
        prompt=step["prompt"],
    )
    # Release any row lock/transaction before calling the LLM
    await session.commit()
    started = time.perf_counter()
    agent = BaseAgent(name=workflow.name, role=f"{workflow.category or 'general'} workflows")
    usage = LLMUsage()
    output = None
    run_status = "failed"
    try:
        result = await agent.execute_task(step["prompt"], tools, context=inputs or None)
        usage = result["usage"] or usage
        output = result["output"]
        run_status = result["status"]
    finally:
        await finalize_reservation(
            tools.organization_id,
            reservation_id,
            usage,
            prompt=step["prompt"],
            response=output,
            latency_ms=int((time.perf_counter() - started) * 1000),
            status=run_status,
        )
    if result["status"] == "blocked":
        raise ErpValidationError(result["output"])
    return {"output": result["output"], "tool_calls": result["tool_calls"]}
