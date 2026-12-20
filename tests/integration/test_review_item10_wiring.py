"""Tests for Review Item 10: Connector import Celery task, API, sync logs, and record updates."""

from datetime import datetime, timezone
from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from apps.api.main import app
from apps.worker.tasks.connectors import import_connector_entities_task
from packages.auth.tokens import create_access_token
from packages.connectors.importer import import_connector_entities
from packages.database.core import AsyncSessionLocal
from packages.database.tenant_context import set_tenant_context
from packages.database.models import (
    Connector,
    ConnectorConfig,
    ConnectorStatus,
    ConnectorSyncLog,
    Organization,
    OrganizationMember,
    Product,
    SyncStatus,
    User,
)

pytestmark = pytest.mark.asyncio


async def _setup_org_and_connector(provider: str = "shopify"):
    org_id = uuid4()
    user_id = uuid4()
    conn_id = uuid4()
    email = f"owner-{uuid4().hex[:8]}@example.com"
    async with AsyncSessionLocal() as session:
        session.add(Organization(id=org_id, name="Conn Test Org", slug=f"conn-{uuid4().hex[:8]}"))
        await session.flush()
        await set_tenant_context(session, org_id)
        session.add(User(id=user_id, organization_id=org_id, email=email, password_hash="hashed", first_name="Test", last_name="Owner", full_name="Test Owner", is_active=True, is_verified=True))
        session.add(OrganizationMember(organization_id=org_id, user_id=user_id, role="owner"))
        await session.commit()
    async with AsyncSessionLocal() as session:
        await set_tenant_context(session, org_id)
        session.add(
            Connector(
                id=conn_id,
                organization_id=org_id,
                name="Shop Test",
                slug=f"shop-{uuid4().hex[:8]}",
                type="erp",
                implementation_type="REST",
                provider=provider,
                status=ConnectorStatus.CONNECTED,
                is_active=True,
                current_sync_status=SyncStatus.IDLE,
            )
        )
        session.add(
            ConnectorConfig(
                connector_id=conn_id,
                name="default",
                config_type="credentials",
                connection_details={"shop_domain": "test.myshopify.com", "access_token": "tok"},
                is_valid=True,
            )
        )
        await session.commit()
    token = create_access_token(user_id=user_id, email=email, org_id=org_id, role="owner")
    return org_id, conn_id, {"Authorization": f"Bearer {token}"}


async def test_importer_updates_changed_records_and_skips_unchanged():
    org_id, _, _ = await _setup_org_and_connector("shopify")
    fake = MagicMock()
    fake.last_next_page_info = None
    fake.read = AsyncMock(
        return_value=[{"id": 1, "title": "Widget v1", "variants": [{"sku": "SKU-1", "price": "10.00", "currency": "USD"}]}]
    )

    async with AsyncSessionLocal() as session:
        await set_tenant_context(session, org_id)
        r1 = await import_connector_entities(session, org_id, fake, "shopify", "products")
        assert r1["imported"] == 1 and r1["updated"] == 0 and r1["skipped_duplicates"] == 0

        # Same payload -> skipped
        r2 = await import_connector_entities(session, org_id, fake, "shopify", "products")
        assert r2["imported"] == 0 and r2["updated"] == 0 and r2["skipped_duplicates"] == 1

        # Changed price & title -> updated
        fake.read = AsyncMock(
            return_value=[{"id": 1, "title": "Widget v2", "variants": [{"sku": "SKU-1", "price": "15.50", "currency": "USD"}]}]
        )
        r3 = await import_connector_entities(session, org_id, fake, "shopify", "products")
        assert r3["imported"] == 0 and r3["updated"] == 1 and r3["skipped_duplicates"] == 0

        prod = (await session.execute(select(Product).where(Product.organization_id == org_id, Product.sku == "SKU-1"))).scalar_one()
        assert prod.name == "Widget v2"
        assert prod.unit_price == Decimal("15.50")


async def test_import_task_advances_cursor_only_on_success_and_logs_errors():
    org_id, conn_id, headers = await _setup_org_and_connector("shopify")
    old_cursor = datetime(2025, 1, 1, 0, 0, tzinfo=timezone.utc)
    async with AsyncSessionLocal() as session:
        await set_tenant_context(session, org_id)
        conn = await session.get(Connector, conn_id)
        conn.last_sync_at = old_cursor.replace(tzinfo=None)
        await session.commit()

    # 1. Fatal error must NOT advance last_sync_at
    bad_adapter = MagicMock()
    bad_adapter.credentials = {"shop_domain": "test.myshopify.com", "access_token": "tok"}
    bad_adapter.disconnect = AsyncMock()
    bad_adapter.read = AsyncMock(side_effect=RuntimeError("boom"))
    with patch("apps.worker.tasks.connectors.build_connector", return_value=bad_adapter):
        res_fail = await import_connector_entities_task.run(str(org_id), str(conn_id), ["products"])
    assert res_fail["status"] == "failed"
    async with AsyncSessionLocal() as session:
        await set_tenant_context(session, org_id)
        conn = await session.get(Connector, conn_id)
        assert conn.last_sync_at == old_cursor.replace(tzinfo=None)

    # 2. Partial success with a row error MUST log the row error and NOT advance last_sync_at (so failed rows are retried)
    good_adapter = MagicMock()
    good_adapter.credentials = {"shop_domain": "test.myshopify.com", "access_token": "tok"}
    good_adapter.last_next_page_info = None
    good_adapter.disconnect = AsyncMock()
    good_adapter.read = AsyncMock(
        return_value=[
            {"id": 10, "title": "Good Item", "variants": [{"sku": "OK-1", "price": "5.00"}]},
            {"id": 11, "title": "", "variants": [{"sku": "BAD-1", "price": "5.00"}]},
        ]
    )
    with patch("apps.worker.tasks.connectors.build_connector", return_value=good_adapter):
        res_ok = await import_connector_entities_task.run(str(org_id), str(conn_id), ["products"])
    assert res_ok["status"] == "partial"
    assert res_ok["imported"] == 1
    assert res_ok["failed"] == 1

    async with AsyncSessionLocal() as session:
        await set_tenant_context(session, org_id)
        conn = await session.get(Connector, conn_id)
        assert conn.last_sync_at == old_cursor.replace(tzinfo=None)
        logs = (await session.execute(select(ConnectorSyncLog).where(ConnectorSyncLog.connector_id == conn_id))).scalars().all()
        assert len(logs) == 2

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        with patch("apps.worker.tasks.connectors.import_connector_entities_task.delay") as mock_delay:
            mock_delay.return_value = MagicMock(id="task-123")
            r_imp = await client.post(f"/api/v1/connectors/{conn_id}/import", headers=headers)
            assert r_imp.status_code == 202, r_imp.text
        r_logs = await client.get(f"/api/v1/connectors/{conn_id}/sync-logs", headers=headers)
        assert r_logs.status_code == 200, r_logs.text
        data = r_logs.json()
        assert len(data) == 2
        assert any(entry["failed_count"] == 1 and entry["error_details"]["errors"] for entry in data)
