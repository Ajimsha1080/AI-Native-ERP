"""
Compliance and GDPR API routes.
Provides GDPR Data Portability (Article 20), Right to Erasure (Article 17), and Enterprise Audit Trail Exports.
"""

from typing import Dict, Any, List, Optional
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID, uuid4
import hashlib
import hmac
import json
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, status, Query
from fastapi.encoders import jsonable_encoder
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from sqlalchemy import select, delete
import io
import csv
import logging

import stripe

from packages.billing.stripe_client import StripeBillingClient
from packages.database.tenant_context import TenantDB
from packages.database.tenant_data import ERASURE_DELAY_DAYS, export_organization
from packages.auth.dependencies import CurrentUser, require_role
from packages.database.models import (
    Organization, User, UserRole, Agent, Workflow,
    AuditEvent, AuditEventType
)
from packages.security.middleware import token_blacklist_store

logger = logging.getLogger("api.compliance")

router = APIRouter(prefix="/compliance", tags=["Compliance & GDPR"])


async def build_tenant_export_payload(db: TenantDB, organization_id: UUID, requested_by: UUID) -> Dict[str, Any]:
    """Build the full GDPR Article 20 export payload and record an audit event."""
    tables = await export_organization(db, organization_id)
    if "organizations" not in tables:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Organization not found")
    export_payload = jsonable_encoder(
        {
            "export_metadata": {
                "requested_by": requested_by,
                "organization_id": organization_id,
                "exported_at": datetime.now(timezone.utc),
                "note": "All stored rows by table. Passwords, keys and search vectors are left out.",
            },
            "data": tables,
        }
    )

    audit = AuditEvent(
        organization_id=organization_id,
        user_id=requested_by,
        event_type=AuditEventType.SETTINGS_UPDATE,
        event_name="GDPR Data Export",
        description="Full tenant data archive generated and exported.",
        meta_data={"requested_by": str(requested_by)},
    )
    db.add(audit)
    await db.commit()
    return export_payload


@router.get("/export")
async def export_tenant_data(
    current_user: CurrentUser,
    db: TenantDB,
    _: None = Depends(require_role("owner", "admin")),
):
    """
    GDPR Article 20: every row stored for the organization, as JSON.
    """
    return await build_tenant_export_payload(db, current_user.org_id, current_user.user_id)


def _export_dir(org_id: UUID) -> Path:
    from packages.config import get_settings
    d = Path(get_settings().upload_dir) / str(org_id) / "exports"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _sign_export(org_id: UUID, job_id: UUID, expires_ts: int) -> str:
    from packages.config import get_settings
    key = get_settings().secret_key.encode("utf-8")
    msg = f"{org_id}:{job_id}:{expires_ts}".encode("utf-8")
    return hmac.new(key, msg, hashlib.sha256).hexdigest()


async def _write_export_file(org_id: UUID, user_id: UUID, job_id: UUID) -> None:
    from packages.database.core import async_session_scope
    from packages.database.tenant_context import set_tenant_context
    async with async_session_scope() as session:
        await set_tenant_context(session, org_id)
        payload = await build_tenant_export_payload(session, org_id, user_id)
    target = _export_dir(org_id) / f"{job_id}.json"
    target.write_text(json.dumps(payload), encoding="utf-8")


@router.post("/export/async", status_code=status.HTTP_202_ACCEPTED)
async def request_async_export(
    background_tasks: BackgroundTasks,
    current_user: CurrentUser,
    ttl_seconds: int = Query(3600, ge=60, le=86400),
    _: None = Depends(require_role("owner", "admin")),
):
    """Build the tenant export in the background and return a signed, expiring download URL."""
    job_id = uuid4()
    expires_ts = int((datetime.now(timezone.utc) + timedelta(seconds=ttl_seconds)).timestamp())
    sig = _sign_export(current_user.org_id, job_id, expires_ts)
    background_tasks.add_task(_write_export_file, current_user.org_id, current_user.user_id, job_id)
    return {
        "job_id": str(job_id),
        "status": "processing",
        "expires_at": datetime.fromtimestamp(expires_ts, tz=timezone.utc).isoformat(),
        "download_url": f"/api/v1/compliance/export/download/{job_id}?expires={expires_ts}&sig={sig}",
    }


@router.get("/export/download/{job_id}")
async def download_async_export(
    job_id: UUID,
    current_user: CurrentUser,
    expires: int = Query(...),
    sig: str = Query(...),
    _: None = Depends(require_role("owner", "admin")),
):
    """Download a background export after verifying org ownership, signature, and expiry."""
    expected = _sign_export(current_user.org_id, job_id, expires)
    if not hmac.compare_digest(expected, sig):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Invalid export download signature.")
    if int(datetime.now(timezone.utc).timestamp()) > expires:
        raise HTTPException(status_code=status.HTTP_410_GONE, detail="Export download link has expired.")
    target = _export_dir(current_user.org_id) / f"{job_id}.json"
    if not target.exists():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Export is still processing or not found.")
    return FileResponse(
        path=str(target),
        media_type="application/json",
        filename=f"tenant_export_{current_user.org_id}_{job_id}.json",
    )


@router.get("/audit-export")
async def export_audit_trail(
    current_user: CurrentUser,
    db: TenantDB,
    format: str = Query("json", pattern="^(json|csv)$"),
    limit: int = Query(1000, le=5000),
    _: None = Depends(require_role("owner", "admin")),
):
    """
    Exports organization audit event logs for compliance and regulatory review.
    """
    res = await db.execute(
        select(AuditEvent)
        .where(AuditEvent.organization_id == current_user.org_id)
        .order_by(AuditEvent.event_time.desc())
        .limit(limit)
    )
    events = res.scalars().all()

    if format == "csv":
        def csv_safe(val: Any) -> str:
            s = "" if val is None else str(val)
            return f"'{s}" if s and s[0] in ("=", "+", "-", "@", "\t", "\r") else s

        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(["ID", "Timestamp", "User Email", "Event Type", "Event Name", "Description"])
        for evt in events:
            writer.writerow([
                csv_safe(evt.id),
                csv_safe(evt.event_time.isoformat() if evt.event_time else ""),
                csv_safe(evt.user_email or ""),
                csv_safe(evt.event_type),
                csv_safe(evt.event_name),
                csv_safe(evt.description or ""),
            ])
        output.seek(0)
        return StreamingResponse(
            iter([output.getvalue()]),
            media_type="text/csv",
            headers={"Content-Disposition": f"attachment; filename=audit_export_{current_user.org_id}.csv"}
        )

    return [
        {
            "id": str(evt.id),
            "timestamp": evt.event_time.isoformat() if evt.event_time else None,
            "user_id": str(evt.user_id) if evt.user_id else None,
            "user_email": evt.user_email,
            "event_type": str(evt.event_type),
            "event_name": evt.event_name,
            "description": evt.description,
            "metadata": evt.meta_data,
        }
        for evt in events
    ]


async def close_organization_workspace(db: TenantDB, org_id: UUID, current_user: CurrentUser) -> Dict[str, Any]:
    """Close the workspace immediately, revoke all members, cancel billing, and schedule erasure."""
    org_res = await db.execute(select(Organization).where(Organization.id == org_id))
    org = org_res.scalar_one_or_none()
    if not org:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Organization not found")

    org.status = "archived"
    org_settings = dict(org.settings or {})
    org_settings["deleted_at"] = datetime.now(timezone.utc).isoformat()
    org_settings["deletion_requested_by"] = str(current_user.user_id)
    org.settings = org_settings

    users = await db.execute(select(User).where(User.organization_id == org_id))
    for user in users.scalars().all():
        user.is_active = False
        user.status = "inactive"

    db.add(AuditEvent(
        organization_id=org.id,
        user_id=current_user.user_id,
        user_email=current_user.email,
        event_type=AuditEventType.SETTINGS_UPDATE,
        event_name="Organization Closed",
        description=f"The owner closed the organization. Its data is erased after {ERASURE_DELAY_DAYS} days.",
    ))
    await db.commit()

    if (org.settings or {}).get("stripe_subscription_id"):
        try:
            await StripeBillingClient.cancel_subscription(org_id)
        except Exception as exc:
            logger.exception("Subscription of closed organization %s was not cancelled; scheduling retry", org_id)
            try:
                import sentry_sdk
                sentry_sdk.capture_exception(exc)
            except Exception:
                pass
            try:
                from apps.worker.tasks.billing import retry_cancel_subscription_task
                retry_cancel_subscription_task.delay(str(org_id))
            except Exception:
                logger.error("Could not enqueue Stripe cancellation retry for closed organization %s", org_id)
            db.add(AuditEvent(
                organization_id=org.id,
                user_id=current_user.user_id,
                user_email=current_user.email,
                event_type=AuditEventType.SETTINGS_UPDATE,
                event_name="Stripe Cancellation Failed",
                description=f"Stripe cancellation failed on workspace close ({type(exc).__name__}); retry scheduled.",
                result="failure",
            ))
            await db.commit()

    erase_on = datetime.now(timezone.utc) + timedelta(days=ERASURE_DELAY_DAYS)
    return {
        "status": "scheduled",
        "message": f"The workspace is closed. All its data is erased permanently after {erase_on.date().isoformat()}.",
        "organization_id": str(org.id),
        "erase_after": erase_on.isoformat(),
    }


@router.post("/delete-account")
async def delete_account_and_tenant(
    current_user: CurrentUser,
    db: TenantDB,
    confirm_text: str = Query(..., description="Must equal 'DELETE-MY-DATA' to confirm erasure"),
    _: None = Depends(require_role("owner")),
):
    """
    GDPR Article 17: close the organization now and erase all its data after a delay.

    Every member loses access immediately. The daily `cleanup.erase_closed_organizations`
    task deletes the rows once ERASURE_DELAY_DAYS have passed. Backups expire on their own schedule.
    """
    if confirm_text != "DELETE-MY-DATA":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Confirmation text must equal 'DELETE-MY-DATA' to authorize irreversible data erasure."
        )

    return await close_organization_workspace(db, current_user.org_id, current_user)


@router.get("/langsmith/status")
@router.get("/observability")
async def get_langsmith_status(
    current_user: CurrentUser,
    _: None = Depends(require_role("owner", "admin", "manager")),
):
    """
    Returns live LangSmith agent tracing and observability health status,
    active project name, API endpoint, and connection diagnostic telemetry.
    """
    from packages.observability.langsmith_client import langsmith_manager
    status_data = langsmith_manager.test_connection()
    return {
        **status_data,
        "tenant_id": str(current_user.org_id),
        "requested_by": str(current_user.user_id),
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }

