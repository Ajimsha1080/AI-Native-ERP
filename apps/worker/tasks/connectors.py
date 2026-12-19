"""
Connector tasks: check an integration connection and read its records.

The adapters retry failed requests themselves, so the tasks do not.
"""

import logging
import time
from typing import Any, Dict, Tuple
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.worker.runtime import async_task, tenant_session
from packages.connectors.base import BaseConnector
from packages.connectors.registry import PROVIDERS, build_connector, find_provider
from packages.database.models import Integration, IntegrationConnection
from packages.database.models.base import utc_now
from packages.database.models.integration import IntegrationStatus

logger = logging.getLogger("worker.connectors")


async def _load(session: AsyncSession, organization_id: str, connection_id: str) -> Tuple[IntegrationConnection, BaseConnector]:
    """The connection and its adapter. Connections have no tenant column, so join their integration."""
    row = (
        await session.execute(
            select(IntegrationConnection, Integration.provider)
            .join(Integration, Integration.id == IntegrationConnection.integration_id)
            .where(
                IntegrationConnection.id == UUID(connection_id),
                Integration.organization_id == UUID(organization_id),
            )
        )
    ).first()
    if row is None:
        raise ValueError(f"IntegrationConnection {connection_id} not found")
    connection, provider_name = row
    provider = find_provider(provider_name or "") or PROVIDERS["custom"]
    return connection, build_connector(provider, UUID(organization_id), connection.connection_config or {})


def _error_text(exc: Exception) -> str:
    """Without the remote response body, which may contain customer data."""
    code = getattr(exc, "status_code", None)
    return f"HTTP {code}" if code else type(exc).__name__


@async_task(bind=True, name="connector.test_connection")
async def verify_connection_task(self, organization_id: str, connection_id: str) -> Dict[str, Any]:
    """Call the provider once and store whether the connection works."""
    started = time.perf_counter()
    async with tenant_session(organization_id) as session:
        connection, connector = await _load(session, organization_id, connection_id)
        error = None
        details: Dict[str, Any] = {}
        try:
            details = await connector.test_connection()
            if details.get("status") not in ("Healthy", "Connected"):
                error = str(details.get("message") or details.get("status"))
        except Exception as exc:
            logger.warning("Connection %s failed: %s", connection_id, type(exc).__name__)
            error = _error_text(exc)
        finally:
            await connector.disconnect()

        connection.status = IntegrationStatus.FAILED if error else IntegrationStatus.ACTIVE
        connection.health_error = error
        connection.last_health_check_at = utc_now()
        if not error:
            connection.is_verified = True
            connection.last_verified_at = utc_now()
        await session.commit()
    return {
        "status": "failed" if error else "success",
        "connection_id": connection_id,
        "details": details,
        "error": error,
        "test_time": round(time.perf_counter() - started, 3),
    }


@async_task(bind=True, name="connector.sync_data")
async def sync_data_task(self, organization_id: str, connection_id: str) -> Dict[str, Any]:
    """Read all records the provider offers and store the outcome. Records are counted, not imported."""
    started = time.perf_counter()
    async with tenant_session(organization_id) as session:
        connection, connector = await _load(session, organization_id, connection_id)
        error = None
        result: Dict[str, Any] = {}
        try:
            result = await connector.sync()
        except Exception as exc:
            logger.warning("Sync of connection %s failed: %s", connection_id, type(exc).__name__)
            error = _error_text(exc)
        finally:
            await connector.disconnect()

        connection.status = IntegrationStatus.FAILED if error else IntegrationStatus.ACTIVE
        connection.health_error = error
        if not error:
            connection.last_sync_at = utc_now()
            if connector.credentials != connection.connection_config:
                connection.connection_config = dict(connector.credentials)  # refreshed OAuth tokens
        await session.commit()
    return {
        "status": "failed" if error else "success",
        "connection_id": connection_id,
        "sync_result": result,
        "error": error,
        "duration_seconds": round(time.perf_counter() - started, 3),
    }
