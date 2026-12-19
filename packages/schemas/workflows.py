"""Workflow API schemas. Field names match the Workflow and WorkflowExecution models."""

from datetime import datetime
from typing import Any, Dict, List, Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from packages.database.models import WorkflowStatus


class WorkflowStepInput(BaseModel):
    """One step: either an ERP tool with its inputs, or a prompt for an AI agent."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(..., min_length=1, max_length=100)
    tool: Optional[str] = None
    inputs: Optional[Dict[str, Any]] = None
    prompt: Optional[str] = Field(None, max_length=4000)


class WorkflowCreate(BaseModel):
    """Without steps, the workflow runs the standard steps of its category."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(..., min_length=1, max_length=255)
    description: Optional[str] = Field(None, max_length=2000)
    category: Optional[str] = Field(None, min_length=1, max_length=100)
    steps: Optional[List[WorkflowStepInput]] = Field(None, min_length=1, max_length=50)
    cron: Optional[str] = Field(
        None, max_length=100, description="Five-field cron expression in UTC, for example '0 8 * * 1-5'."
    )


class WorkflowUpdate(BaseModel):
    """Fields that are left out keep their value. `cron: null` turns the schedule off."""

    model_config = ConfigDict(extra="forbid")

    name: Optional[str] = Field(None, min_length=1, max_length=255)
    description: Optional[str] = Field(None, max_length=2000)
    category: Optional[str] = Field(None, min_length=1, max_length=100)
    steps: Optional[List[WorkflowStepInput]] = Field(None, min_length=1, max_length=50)
    cron: Optional[str] = Field(None, max_length=100)
    status: Optional[WorkflowStatus] = None


class WorkflowResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    slug: str
    description: Optional[str] = None
    category: Optional[str] = None
    status: WorkflowStatus
    is_active: bool
    trigger_type: str
    trigger_config: Optional[Dict[str, Any]] = None
    definition: Optional[Dict[str, Any]] = None
    total_executions: int
    successful_executions: int
    failed_executions: int
    last_execution_at: Optional[datetime] = None
    last_execution_result: Optional[str] = None
    created_at: datetime
    updated_at: datetime


class WorkflowExecutionRequest(BaseModel):
    input_data: Optional[Dict[str, Any]] = Field(None, description="Values passed to every step")


class WorkflowExecutionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    workflow_id: UUID
    triggered_by_id: Optional[UUID] = None
    trigger_type: str
    trigger_data: Optional[Dict[str, Any]] = None
    status: str
    result: Optional[Dict[str, Any]] = None
    error_message: Optional[str] = None
    step_logs: Optional[List[Dict[str, Any]]] = None
    total_steps: Optional[int] = None
    steps_completed: int
    steps_failed: int
    started_at: datetime
    completed_at: Optional[datetime] = None
    duration_seconds: Optional[int] = None
