"""Connectors Hub and ERP Integration Routes."""
import logging
import re
import time
from datetime import datetime
from typing import Annotated, Any, Dict, List, Optional
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import desc, select

from packages.auth.dependencies import CurrentUser, UserTokenPayload, require_min_role
from packages.connectors.registry import (
    PROVIDERS, Provider, build_connector, find_provider, missing_credentials
)
from packages.database.models import (
    AuditEvent, AuditEventType, Connector, ConnectorConfig, ConnectorStatus, ConnectorSyncLog, SyncStatus
)
from packages.database.models.base import utc_now
from packages.database.tenant_context import TenantDB
from packages.security.outbound import OutboundUrlError

logger = logging.getLogger("api.connectors")

router = APIRouter(prefix="/connectors", tags=["Connectors"])

Manager = Annotated[UserTokenPayload, Depends(require_min_role("manager"))]
Admin = Annotated[UserTokenPayload, Depends(require_min_role("admin"))]


class ConnectorCredentials(BaseModel):
    integration_type: str = Field(..., max_length=100, description="Provider id from /connectors/available")
    credentials: Dict[str, Any] = Field(default_factory=dict)


class ConnectorCreate(ConnectorCredentials):
    name: Optional[str] = Field(None, min_length=1, max_length=255)
    webhook_secret: Optional[str] = Field(
        None, min_length=16, max_length=500, description="Secret the provider signs its webhooks with"
    )


class ConnectionTestResponse(BaseModel):
    status: str  # "connected" or "failed"
    message: str
    latency_ms: Optional[float] = None
    capabilities: List[str] = []


class ConnectorResponse(BaseModel):
    """Credentials are never returned."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    provider: Optional[str] = None
    type: str
    status: str
    is_active: bool
    capabilities: Optional[List[str]] = None
    last_error: Optional[str] = None
    last_health_check: Optional[datetime] = None
    current_sync_status: str
    last_sync_at: Optional[datetime] = None
    last_sync_error: Optional[str] = None
    created_at: Optional[datetime] = None
    webhook_path: Optional[str] = None


class SyncResponse(BaseModel):
    ok: bool
    status: str
    message: str
    records_read: int


def _provider(value: str, credentials: Dict[str, Any]) -> Provider:
    provider = find_provider(value)
    if provider is None:
        raise HTTPException(
            status_code=422, detail=f"Unknown provider '{value}'. Available: {', '.join(PROVIDERS)}"
        )
    missing = missing_credentials(provider, credentials)
    if missing:
        raise HTTPException(status_code=422, detail=f"{provider.name} needs: {', '.join(missing)}")
    return provider


def _reason(exc: Exception) -> str:
    """Text for the customer. Remote response bodies and internal errors stay in the server log."""
    if isinstance(exc, OutboundUrlError):
        return str(exc)
    code = getattr(exc, "status_code", None)
    if code in (401, 403):
        return "The provider rejected the credentials."
    if code:
        return f"The provider answered with HTTP {code}."
    return "The provider could not be reached."


async def _check(provider: Provider, organization_id: UUID, credentials: Dict[str, Any]) -> ConnectionTestResponse:
    """Call the provider once and report what really happened."""
    connector = build_connector(provider, organization_id, credentials, max_retries=0)
    started = time.perf_counter()
    try:
        if not await connector.authenticate():
            return ConnectionTestResponse(status="failed", message="The credentials are incomplete or were rejected.")
        result = await connector.test_connection()
        latency = round((time.perf_counter() - started) * 1000, 1)
        if result.get("status") not in ("Healthy", "Connected"):
            return ConnectionTestResponse(
                status="failed", message="The provider rejected the credentials.", latency_ms=latency
            )
        return ConnectionTestResponse(
            status="connected",
            message="Connection verified.",
            latency_ms=latency,
            capabilities=await connector.discover_capabilities(),
        )
    except Exception as exc:
        logger.warning("Connection test for %s failed: %s", provider.id, type(exc).__name__)
        return ConnectionTestResponse(status="failed", message=_reason(exc))
    finally:
        await connector.disconnect()


async def _get(db: TenantDB, connector_id: UUID, organization_id: UUID, *, lock: bool = False) -> Connector:
    query = select(Connector).where(Connector.id == connector_id, Connector.organization_id == organization_id)
    if lock:
        query = query.with_for_update()
    connector = (await db.execute(query)).scalar_one_or_none()
    if connector is None:
        raise HTTPException(status_code=404, detail="Connector not found")
    return connector


def _response(connector: Connector) -> ConnectorResponse:
    response = ConnectorResponse.model_validate(connector)
    response.webhook_path = f"/api/v1/webhooks/{connector.organization_id}/{connector.id}"
    return response


def _audit(user: UserTokenPayload, event: AuditEventType, name: str, description: str, ok: bool) -> AuditEvent:
    return AuditEvent(
        organization_id=user.org_id,
        user_id=user.user_id,
        user_email=user.email,
        user_role=user.role,
        event_type=event,
        event_name=name,
        description=description,
        result="success" if ok else "failure",
    )


@router.get("/available")
async def get_available_connectors():
    """Providers that can be connected, with the credentials each one needs."""
    return [provider.describe() for provider in PROVIDERS.values()]


@router.get("", response_model=List[ConnectorResponse])
async def list_connectors(current_user: CurrentUser, db: TenantDB):
    """List all registered connectors for the authenticated tenant."""
    result = await db.execute(
        select(Connector).where(Connector.organization_id == current_user.org_id).order_by(desc(Connector.created_at))
    )
    return [_response(connector) for connector in result.scalars()]


@router.post("/test", response_model=ConnectionTestResponse)
async def test_connection(data: ConnectorCredentials, current_user: Manager):
    """Try credentials against the provider without storing them."""
    return await _check(_provider(data.integration_type, data.credentials), current_user.org_id, data.credentials)


@router.post("", response_model=ConnectorResponse, status_code=status.HTTP_201_CREATED)
async def create_connector(data: ConnectorCreate, current_user: Manager, db: TenantDB):
    """Verify the credentials with the provider and, if they work, store them encrypted."""
    provider = _provider(data.integration_type, data.credentials)
    check = await _check(provider, current_user.org_id, data.credentials)
    if check.status != "connected":
        raise HTTPException(status_code=422, detail=f"{provider.name} was not connected. {check.message}")

    name = (data.name or provider.name).strip()
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:80] or provider.id
    connector = Connector(
        id=uuid4(),
        organization_id=current_user.org_id,
        name=name,
        slug=f"{slug}-{uuid4().hex[:8]}",
        type=provider.type,
        implementation_type="REST",
        provider=provider.id,
        status=ConnectorStatus.CONNECTED,
        is_active=True,
        health_score=100,
        last_health_check=utc_now(),
        capabilities=check.capabilities,
        current_sync_status=SyncStatus.IDLE,
        supports_webhooks=data.webhook_secret is not None,
    )
    db.add(connector)
    db.add(
        ConnectorConfig(
            connector_id=connector.id,
            name="default",
            config_type="credentials",
            connection_details=data.credentials,
            api_secret=data.webhook_secret,
            is_valid=True,
            last_validated_at=utc_now(),
            created_by_id=current_user.user_id,
        )
    )
    db.add(_audit(current_user, AuditEventType.CONNECTOR_CONNECT, f"Connector added: {name}",
                  f"{provider.name} was verified and connected.", True))
    await db.commit()
    return _response(connector)


@router.post("/{connector_id}/sync", response_model=SyncResponse)
async def trigger_sync(connector_id: UUID, current_user: Manager, db: TenantDB):
    """
    Read the provider's records now and log how many were read.

    Records are counted, not copied into the ERP tables.
    """
    connector = await _get(db, connector_id, current_user.org_id, lock=True)
    if connector.current_sync_status == SyncStatus.SYNCING:
        raise HTTPException(status_code=409, detail="A sync is already running")
    config = (
        await db.execute(
            select(ConnectorConfig).where(
                ConnectorConfig.connector_id == connector.id, ConnectorConfig.config_type == "credentials"
            )
        )
    ).scalar_one_or_none()
    provider = find_provider(connector.provider or "")
    if config is None or provider is None:
        raise HTTPException(status_code=409, detail="This connector has no credentials. Remove it and connect again.")

    connector.current_sync_status = SyncStatus.SYNCING
    log = ConnectorSyncLog(
        connector_id=connector.id, sync_type="manual", sync_start_time=utc_now(), status=SyncStatus.SYNCING
    )
    db.add(log)
    credentials = dict(config.connection_details or {})
    await db.commit()

    adapter = build_connector(provider, current_user.org_id, credentials)
    error: Optional[str] = None
    result: Dict[str, Any] = {}
    try:
        result = await adapter.sync()
        outcome = SyncStatus.PARTIAL if result["status"] == "partial" else SyncStatus.COMPLETED
    except Exception as exc:
        logger.warning("Sync of connector %s failed: %s", connector.id, type(exc).__name__)
        outcome, error = SyncStatus.FAILED, _reason(exc)
    finally:
        await adapter.disconnect()

    if adapter.credentials != credentials:
        config.connection_details = dict(adapter.credentials)  # refreshed OAuth tokens
    records = int(result.get("records_processed", 0))
    failed_parts = result.get("errors") or []
    ok = outcome != SyncStatus.FAILED
    log.status = outcome
    log.sync_end_time = utc_now()
    log.duration_seconds = round((log.sync_end_time - log.sync_start_time).total_seconds())
    log.total_records = log.success_count = records
    log.failed_count = len(failed_parts)
    log.error_message = error
    log.error_details = {"failed": failed_parts} if failed_parts else None
    connector.current_sync_status = outcome
    connector.last_sync_error = error
    connector.status = ConnectorStatus.CONNECTED if ok else ConnectorStatus.ERROR
    if ok:
        connector.last_sync_at = log.sync_end_time
        connector.sync_error_count = 0
        message = f"Read {records} records from {connector.name}."
        if failed_parts:
            message += f" Not available: {', '.join(failed_parts)}."
    else:
        connector.sync_error_count = (connector.sync_error_count or 0) + 1
        message = f"Sync failed. {error}"
    db.add(_audit(current_user, AuditEventType.CONNECTOR_SYNC, f"Connector sync: {connector.name}", message, ok))
    await db.commit()
    return SyncResponse(ok=ok, status=outcome.value, message=message, records_read=records)


class ImportRequest(BaseModel):
    entity_types: List[str] = Field(default_factory=lambda: ["products", "customers"])


@router.post("/{connector_id}/import", status_code=status.HTTP_202_ACCEPTED)
async def trigger_import(connector_id: UUID, current_user: Manager, db: TenantDB, data: Optional[ImportRequest] = None):
    """Queue a background import of products/customers from a Shopify or QuickBooks connector."""
    connector = await _get(db, connector_id, current_user.org_id, lock=True)
    if connector.current_sync_status == SyncStatus.SYNCING:
        raise HTTPException(status_code=409, detail="A sync or import is already running")
    if (connector.provider or "").lower() not in ("shopify", "quickbooks"):
        raise HTTPException(status_code=422, detail="Entity import is supported for Shopify and QuickBooks connectors.")
    entity_types = (data.entity_types if data else ["products", "customers"]) or ["products", "customers"]
    from apps.worker.tasks.connectors import import_connector_entities_task
    try:
        task = import_connector_entities_task.delay(str(current_user.org_id), str(connector.id), entity_types)
    except Exception as exc:
        logger.warning("Failed to queue connector import %s: %s", connector.id, type(exc).__name__)
        raise HTTPException(status_code=503, detail="Background worker queue is unavailable.")
    return {
        "ok": True,
        "status": "queued",
        "task_id": getattr(task, "id", None),
        "message": f"Import queued for {connector.name} ({', '.join(entity_types)}).",
    }


@router.get("/{connector_id}/sync-logs")
async def list_sync_logs(connector_id: UUID, current_user: CurrentUser, db: TenantDB, limit: int = 20):
    """Return recent sync and import logs for a connector, including row-level errors."""
    await _get(db, connector_id, current_user.org_id)
    cap = max(1, min(limit, 100))
    rows = (
        await db.execute(
            select(ConnectorSyncLog)
            .where(ConnectorSyncLog.connector_id == connector_id)
            .order_by(desc(ConnectorSyncLog.sync_start_time))
            .limit(cap)
        )
    ).scalars().all()
    return [
        {
            "id": str(r.id),
            "sync_type": r.sync_type,
            "status": r.status.value if hasattr(r.status, "value") else str(r.status),
            "sync_start_time": r.sync_start_time.isoformat() if r.sync_start_time else None,
            "sync_end_time": r.sync_end_time.isoformat() if r.sync_end_time else None,
            "duration_seconds": r.duration_seconds,
            "total_records": r.total_records or 0,
            "success_count": r.success_count or 0,
            "failed_count": r.failed_count or 0,
            "error_message": r.error_message,
            "error_details": r.error_details,
        }
        for r in rows
    ]


@router.delete("/{connector_id}")
async def delete_connector(connector_id: UUID, current_user: Admin, db: TenantDB):
    """Remove a connector and its stored credentials."""
    connector = await _get(db, connector_id, current_user.org_id)
    name = connector.name
    await db.delete(connector)
    db.add(_audit(current_user, AuditEventType.CONNECTOR_DISCONNECT, f"Connector removed: {name}",
                  "The connector and its stored credentials were deleted.", True))
    await db.commit()
    return {"ok": True, "message": "Connector removed"}
