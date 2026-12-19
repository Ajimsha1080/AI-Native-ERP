"""
Cleanup tasks.

Background tasks for database retention enforcement, temporary file pruning,
session token cleanup, and log rotation.
"""

import asyncio
from datetime import datetime, timezone, timedelta
from typing import Dict, Any, Optional
from pathlib import Path
import gzip
import logging

from celery import shared_task
from sqlalchemy import delete, select, update

from apps.worker.runtime import all_organization_ids, async_task, tenant_session
from packages.database.models import Organization, Workflow, WorkflowExecution
from packages.database.models.erp.agent_runs import AgentRun
from packages.database.models.erp.sales import Invoice, InvoiceStatus
from packages.database.tenant_data import erase_organization, erasure_due
from packages.config import get_settings

logger = logging.getLogger("worker.cleanup")
settings = get_settings()


@async_task(bind=True, name="cleanup.cleanup_old_executions")
async def cleanup_old_executions_task(
    self,
    days: Optional[int] = None
) -> Dict[str, Any]:
    """Delete agent runs and workflow executions older than the retention period. Audit events are kept."""
    start_time = datetime.now(timezone.utc)
    retention_days = settings.data_retention_days if days is None else days
    cutoff_date = (datetime.now(timezone.utc) - timedelta(days=retention_days)).replace(tzinfo=None)

    runs_deleted = wf_deleted = 0
    for organization_id in await all_organization_ids():
        async with tenant_session(organization_id) as session:
            runs = await session.execute(
                delete(AgentRun).where(AgentRun.organization_id == organization_id, AgentRun.created_at < cutoff_date)
            )
            # Executions have no tenant column; their workflow does
            executions = await session.execute(
                delete(WorkflowExecution)
                .where(
                    WorkflowExecution.started_at < cutoff_date,
                    WorkflowExecution.workflow_id.in_(
                        select(Workflow.id).where(Workflow.organization_id == organization_id)
                    ),
                )
                .execution_options(synchronize_session=False)
            )
            await session.commit()
            runs_deleted += runs.rowcount
            wf_deleted += executions.rowcount

    duration = (datetime.now(timezone.utc) - start_time).total_seconds()
    logger.info(f"Retention cleanup purged {runs_deleted} agent runs and {wf_deleted} workflow executions older than {retention_days} days.")
    return {
        "status": "completed",
        "retention_days": retention_days,
        "agent_runs_deleted": runs_deleted,
        "workflow_executions_deleted": wf_deleted,
        "duration_seconds": duration
    }


@async_task(bind=True, name="cleanup.erase_closed_organizations")
async def erase_closed_organizations_task(self) -> Dict[str, Any]:
    """Permanently delete organizations whose owner asked for it long enough ago."""
    erased, failed = [], []
    for organization_id in await all_organization_ids():
        async with tenant_session(organization_id) as session:
            organization = (
                await session.execute(
                    select(Organization).where(Organization.id == organization_id).with_for_update()
                )
            ).scalar_one_or_none()
            if organization is None or not erasure_due(organization):
                continue
            try:
                await erase_organization(session, organization_id)
                await session.commit()
            except Exception:
                await session.rollback()
                logger.exception("Organization %s could not be erased", organization_id)
                failed.append(str(organization_id))
                continue
            logger.info("Organization %s was erased at the request of its owner", organization_id)
            erased.append(str(organization_id))
    if failed:
        raise RuntimeError(f"Organizations not erased: {', '.join(failed)}")
    return {"status": "completed", "erased": erased}


@async_task(bind=True, name="sales.mark_overdue_invoices")
async def mark_overdue_invoices_task(self) -> Dict[str, Any]:
    """Sent invoices become overdue on the day after their due date."""
    today = datetime.now(timezone.utc).date()
    org_ids = await all_organization_ids()
    sem = asyncio.Semaphore(20)

    async def _mark_org(organization_id) -> int:
        async with sem:
            async with tenant_session(organization_id) as session:
                result = await session.execute(
                    update(Invoice)
                    .where(
                        Invoice.organization_id == organization_id,
                        Invoice.status == InvoiceStatus.SENT,
                        Invoice.due_date < today,
                        Invoice.is_deleted.is_(False),
                    )
                    .values(status=InvoiceStatus.OVERDUE)
                    .execution_options(synchronize_session=False)
                )
                await session.commit()
                return result.rowcount

    counts = await asyncio.gather(*(_mark_org(oid) for oid in org_ids))
    return {"status": "completed", "overdue": sum(counts)}


@shared_task(bind=True, name="cleanup.cleanup_temp_files")
def cleanup_temp_files_task(
    self,
    temp_dir: Optional[str] = None,
    older_than_days: int = 7
) -> Dict[str, Any]:
    """Cleans up temporary files in upload/cache directories."""
    start_time = datetime.now(timezone.utc)
    target_dir = Path(temp_dir or settings.upload_dir)

    if not target_dir.exists():
        return {
            "status": "completed",
            "message": f"Directory {target_dir} does not exist",
            "files_deleted": 0
        }

    cutoff_ts = (datetime.now(timezone.utc) - timedelta(days=older_than_days)).timestamp()
    files_deleted = 0
    bytes_freed = 0

    for file_path in target_dir.rglob("*"):
        if file_path.is_file():
            try:
                if file_path.stat().st_mtime < cutoff_ts:
                    size = file_path.stat().st_size
                    file_path.unlink()
                    files_deleted += 1
                    bytes_freed += size
            except Exception as e:
                logger.warning(f"Failed to delete {file_path}: {e}")

    return {
        "status": "completed",
        "directory": str(target_dir),
        "files_deleted": files_deleted,
        "bytes_freed": bytes_freed,
        "duration_seconds": (datetime.now(timezone.utc) - start_time).total_seconds()
    }


@shared_task(bind=True, name="cleanup.compress_logs")
def compress_logs_task(
    self,
    log_dir: Optional[str] = None,
    older_than_days: int = 7
) -> Dict[str, Any]:
    """Compresses rotated .log files into .gz archives."""
    start_time = datetime.now(timezone.utc)
    target_dir = Path(log_dir or "./logs")

    if not target_dir.exists():
        return {"status": "completed", "files_compressed": 0}

    cutoff_ts = (datetime.now(timezone.utc) - timedelta(days=older_than_days)).timestamp()
    compressed_count = 0

    for log_file in target_dir.glob("*.log"):
        if log_file.is_file() and log_file.stat().st_mtime < cutoff_ts:
            gz_path = log_file.with_suffix(".log.gz")
            try:
                with open(log_file, "rb") as f_in, gzip.open(gz_path, "wb") as f_out:
                    f_out.writelines(f_in)
                log_file.unlink()
                compressed_count += 1
            except Exception as e:
                logger.warning(f"Failed to compress {log_file}: {e}")

    return {
        "status": "completed",
        "files_compressed": compressed_count,
        "duration_seconds": (datetime.now(timezone.utc) - start_time).total_seconds()
    }