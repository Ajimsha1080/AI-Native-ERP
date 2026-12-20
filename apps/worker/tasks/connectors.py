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


@async_task(bind=True, name="connector.import_entities")
async def import_connector_entities_task(
    self,
    organization_id: str,
    connector_id: str,
    entity_types: list[str] | None = None,
) -> Dict[str, Any]:
    """Import products and customers from a Connector into ERP tables with incremental cursor tracking."""
    from packages.connectors.importer import import_connector_entities
    from packages.database.models import Connector, ConnectorConfig, ConnectorStatus, ConnectorSyncLog, SyncStatus

    org_uuid = UUID(organization_id)
    conn_uuid = UUID(connector_id)
    targets = entity_types or ["products", "customers"]
    started_at = utc_now()

    async with tenant_session(organization_id) as session:
        connector = (
            await session.execute(
                select(Connector).where(Connector.id == conn_uuid, Connector.organization_id == org_uuid)
            )
        ).scalar_one_or_none()
        if connector is None:
            return {"status": "missing", "connector_id": connector_id}
        config = (
            await session.execute(
                select(ConnectorConfig).where(
                    ConnectorConfig.connector_id == connector.id, ConnectorConfig.config_type == "credentials"
                )
            )
        ).scalar_one_or_none()
        provider = find_provider(connector.provider or "")
        if config is None or provider is None:
            return {"status": "failed", "connector_id": connector_id, "error": "Missing credentials or provider"}

        from datetime import datetime as _dt

        meta = dict(connector.meta_data or {})
        import_cursors = dict(meta.get("last_import_at") or {})
        import_resume = dict(meta.get("import_resume") or {})
        credentials = dict(config.connection_details or {})
        connector.current_sync_status = SyncStatus.SYNCING
        sync_log = ConnectorSyncLog(
            connector_id=connector.id,
            sync_type="import",
            sync_start_time=started_at,
            status=SyncStatus.SYNCING,
        )
        session.add(sync_log)
        await session.commit()

        adapter = build_connector(provider, org_uuid, credentials)
        total_imported = 0
        total_updated = 0
        total_skipped = 0
        all_errors: list[Dict[str, Any]] = []
        any_has_more = False
        remaining_entities: list[str] = []
        fatal_error: str | None = None
        try:
            for entity in targets:
                raw_cursor = import_cursors.get(entity)
                since = _dt.fromisoformat(raw_cursor) if raw_cursor else None
                res_state = dict(import_resume.get(entity) or {})
                try:
                    res = await import_connector_entities(
                        session=session,
                        organization_id=org_uuid,
                        connector=adapter,
                        provider=provider.id,
                        entity_type=entity,
                        since=since,
                        resume_page_info=res_state.get("page_info"),
                        resume_start_page=int(res_state.get("start_page") or 1),
                    )
                except Exception as exc:
                    # If a Shopify page_info cursor expired (HTTP 400/422/404), clear resume state so next run restarts safely.
                    if res_state.get("page_info") and getattr(exc, "status_code", None) in (400, 404, 422):
                        import_resume.pop(entity, None)
                    raise
                total_imported += int(res.get("imported", 0))
                total_updated += int(res.get("updated", 0))
                total_skipped += int(res.get("skipped_duplicates", 0))
                entity_errors = res.get("errors") or []
                for err in entity_errors:
                    all_errors.append({"entity": entity, **err})
                first_started = res_state.get("first_started_at") or started_at.isoformat()
                had_errors = bool(res_state.get("had_errors")) or bool(entity_errors)
                if res.get("has_more"):
                    any_has_more = True
                    remaining_entities.append(entity)
                    import_resume[entity] = {
                        "page_info": res.get("next_page_info"),
                        "start_page": int(res.get("next_start_page") or 1),
                        "first_started_at": first_started,
                        "had_errors": had_errors,
                    }
                else:
                    import_resume.pop(entity, None)
                    if not had_errors:
                        # Advance this entity's cursor to the FIRST part's start time ONLY when no part had errors.
                        import_cursors[entity] = first_started
        except Exception as exc:
            logger.warning("Import for connector %s failed: %s", connector_id, type(exc).__name__)
            fatal_error = _error_text(exc)
        finally:
            await adapter.disconnect()

        if adapter.credentials != credentials:
            config.connection_details = dict(adapter.credentials)
        ended_at = utc_now()
        sync_log.sync_end_time = ended_at
        sync_log.duration_seconds = round((ended_at - started_at).total_seconds())
        sync_log.total_records = total_imported + total_updated + total_skipped + len(all_errors)
        sync_log.success_count = total_imported + total_updated
        sync_log.failed_count = len(all_errors)
        sync_log.error_message = fatal_error
        sync_log.error_details = {"errors": all_errors[:100]} if all_errors else None

        if fatal_error:
            sync_log.status = SyncStatus.FAILED
            connector.current_sync_status = SyncStatus.FAILED
            connector.last_sync_error = fatal_error
            connector.status = ConnectorStatus.ERROR
            connector.sync_error_count = (connector.sync_error_count or 0) + 1
            meta["import_resume"] = import_resume
            connector.meta_data = meta
        else:
            sync_log.status = SyncStatus.PARTIAL if (all_errors or any_has_more) else SyncStatus.COMPLETED
            connector.current_sync_status = sync_log.status
            connector.last_sync_error = None
            meta["last_import_at"] = import_cursors
            meta["import_resume"] = import_resume
            connector.meta_data = meta
            if not any_has_more and not all_errors:
                connector.last_sync_at = started_at
            connector.status = ConnectorStatus.CONNECTED
            connector.sync_error_count = 0
        await session.commit()

        if not fatal_error and remaining_entities:
            import_connector_entities_task.delay(organization_id, connector_id, remaining_entities)

    return {
        "status": "failed" if fatal_error else ("partial" if (all_errors or any_has_more) else "completed"),
        "has_more": any_has_more,
        "connector_id": connector_id,
        "imported": total_imported,
        "updated": total_updated,
        "skipped_duplicates": total_skipped,
        "failed": len(all_errors),
        "errors": all_errors[:20],
        "error": fatal_error,
    }


@async_task(bind=True, name="connector.import_active_connectors")
async def import_active_connectors_task(self) -> Dict[str, Any]:
    """Queue incremental entity imports for active Shopify and QuickBooks connectors."""
    from packages.database.core import AsyncSessionLocal
    from packages.database.models import Connector, Organization

    queued = 0
    async with AsyncSessionLocal() as session:
        orgs = (await session.execute(select(Organization.id).where(Organization.is_active == True))).scalars().all()  # noqa: E712
    for org_id in orgs:
        async with tenant_session(str(org_id)) as session:
            conns = (
                await session.execute(
                    select(Connector.id).where(
                        Connector.organization_id == org_id,
                        Connector.is_active == True,  # noqa: E712
                        Connector.provider.in_(("shopify", "quickbooks")),
                    )
                )
            ).scalars().all()
            for cid in conns:
                import_connector_entities_task.delay(str(org_id), str(cid))
                queued += 1
    return {"queued": queued}
