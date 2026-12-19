"""
Jobs REST API routes for polling async Celery task status.
"""

import logging
from typing import Any, Literal, Optional
from uuid import UUID, uuid4

from celery.result import AsyncResult
from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from apps.worker.celery import celery_app
from apps.worker.tasks.reports import generate_inventory_report, generate_sales_report
from packages.auth.dependencies import CurrentUser

logger = logging.getLogger("api.jobs")

router = APIRouter(prefix="/jobs", tags=["Async Jobs"])

_REPORTS = {"inventory": generate_inventory_report, "sales": generate_sales_report}


class EnqueueReportRequest(BaseModel):
    report_type: Literal["inventory", "sales"]


class JobResponse(BaseModel):
    job_id: str
    status: str
    message: str


class JobStatusResponse(BaseModel):
    job_id: str
    status: str
    result: Optional[Any] = None
    error: Optional[str] = None


def _prefix(organization_id: UUID) -> str:
    """Job ids start with the tenant, which decides who may read the result."""
    return f"{organization_id}."


@router.post("/reports", response_model=JobResponse, status_code=status.HTTP_202_ACCEPTED)
async def enqueue_report_job(body: EnqueueReportRequest, current_user: CurrentUser):
    job_id = _prefix(current_user.org_id) + str(uuid4())
    try:
        await run_in_threadpool(
            _REPORTS[body.report_type].apply_async, args=[str(current_user.org_id)], task_id=job_id, retry=False
        )
    except Exception:
        logger.exception("Could not queue a report")
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "The report could not be queued. Try again later.")
    return JobResponse(
        job_id=job_id,
        status="queued",
        message=f"{body.report_type.capitalize()} report job queued successfully",
    )


@router.get("/{job_id}/status", response_model=JobStatusResponse)
async def get_job_status(job_id: str, current_user: CurrentUser):
    """Status of a job of the caller's organization. Results are kept for 24 hours."""
    if not job_id.startswith(_prefix(current_user.org_id)):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Job not found")

    def read() -> JobStatusResponse:
        job = AsyncResult(job_id, app=celery_app)
        state = job.state
        if state == "SUCCESS":
            return JobStatusResponse(job_id=job_id, status=state, result=job.result)
        if state == "FAILURE":
            logger.error("Job %s failed: %r", job_id, job.info)
            return JobStatusResponse(job_id=job_id, status=state, error="The job failed.")
        return JobStatusResponse(job_id=job_id, status=state)

    return await run_in_threadpool(read)
