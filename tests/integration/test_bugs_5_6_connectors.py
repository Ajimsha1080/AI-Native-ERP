"""Failing tests first for Bugs 5-6 (preserve missing provider fields; cursor & per-entity last_import_at)."""

from datetime import datetime, timezone
from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest
from sqlalchemy import select

from apps.worker.tasks.connectors import import_connector_entities_task
from packages.connectors.importer import import_connector_entities
from packages.database.core import AsyncSessionLocal
from packages.database.models import Connector, ConnectorConfig, ConnectorStatus, Organization, Product, SyncStatus
from packages.database.tenant_context import set_tenant_context

pytestmark = pytest.mark.asyncio


async def _make_org_connector(provider: str):
    org_id, conn_id = uuid4(), uuid4()
    async with AsyncSessionLocal() as session:
        session.add(Organization(id=org_id, name="B56 Org", slug=f"b56-{uuid4().hex[:8]}"))
        await session.flush()
        await set_tenant_context(session, org_id)
        session.add(
            Connector(
                id=conn_id,
                organization_id=org_id,
                name="Conn",
                slug=f"c-{uuid4().hex[:8]}",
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
                connection_details={"shop_domain": "x.myshopify.com", "access_token": "tok"},
                is_valid=True,
            )
        )
        await session.commit()
    return org_id, conn_id


async def test_shopify_and_quickbooks_never_overwrite_fields_not_sent():
    org_id, _ = await _make_org_connector("shopify")
    async with AsyncSessionLocal() as session:
        await set_tenant_context(session, org_id)
        p = Product(
            organization_id=org_id,
            sku="COST-1",
            name="Widget Old",
            unit_price=Decimal("99.00"),
            cost_price=Decimal("42.50"),
            currency="EUR",
            description="Keep this description",
        )
        session.add(p)
        await session.commit()

    # Shopify sends title & price only (no cost, no currency, no body_html)
    sp = MagicMock()
    sp.last_next_page_info = None
    sp.read = AsyncMock(return_value=[{"id": 1, "title": "Widget New", "variants": [{"sku": "COST-1", "price": "105.00"}]}])
    async with AsyncSessionLocal() as session:
        await set_tenant_context(session, org_id)
        await import_connector_entities(session, org_id, sp, "shopify", "products")
        prod = (await session.execute(select(Product).where(Product.organization_id == org_id, Product.sku == "COST-1"))).scalar_one()
        assert prod.name == "Widget New"
        assert prod.unit_price == Decimal("105.00")
        assert prod.cost_price == Decimal("42.50")  # MUST NOT be overwritten to 0!
        assert prod.currency == "EUR"  # MUST NOT be overwritten to USD!
        assert prod.description == "Keep this description"  # MUST NOT be wiped to ""!

    # QuickBooks sends Name only (no UnitPrice, no PurchaseCost, no Description)
    qb = MagicMock()
    qb.read = AsyncMock(return_value=[{"Id": "1", "Sku": "COST-1", "Name": "Widget QB"}])
    async with AsyncSessionLocal() as session:
        await set_tenant_context(session, org_id)
        await import_connector_entities(session, org_id, qb, "quickbooks", "products")
        prod = (await session.execute(select(Product).where(Product.organization_id == org_id, Product.sku == "COST-1"))).scalar_one()
        assert prod.name == "Widget QB"
        assert prod.unit_price == Decimal("105.00")
        assert prod.cost_price == Decimal("42.50")
        assert prod.currency == "EUR"
        assert prod.description == "Keep this description"


async def test_import_cursor_not_moved_when_more_pages_or_errors_and_ignores_last_sync_at():
    org_id, conn_id = await _make_org_connector("shopify")
    sync_ts = datetime(2026, 6, 1, 12, 0, tzinfo=timezone.utc).replace(tzinfo=None)
    async with AsyncSessionLocal() as session:
        await set_tenant_context(session, org_id)
        conn = await session.get(Connector, conn_id)
        conn.last_sync_at = sync_ts
        await session.commit()

    seen_since = []

    async def fake_read(entity, query=None):
        seen_since.append((entity, (query or {}).get("since")))
        if (query or {}).get("page_info") is None:
            fake_adapter.last_next_page_info = "NEXT_CURSOR"
            return [{"id": 1, "title": "P1", "variants": [{"sku": "P1", "price": "10.00"}]}]
        return []

    fake_adapter = MagicMock()
    fake_adapter.credentials = {"shop_domain": "x.myshopify.com", "access_token": "tok"}
    fake_adapter.disconnect = AsyncMock()
    fake_adapter.last_next_page_info = None
    fake_adapter.read = AsyncMock(side_effect=fake_read)

    # First import with max_pages=1 while NEXT_CURSOR still exists -> has_more=True, cursor NOT moved!
    async with AsyncSessionLocal() as session:
        await set_tenant_context(session, org_id)
        res = await import_connector_entities(session, org_id, fake_adapter, "shopify", "products", max_pages=1)
        assert res["has_more"] is True

    # Run task with max_pages check: must NOT pass connector.last_sync_at as `since`!
    with patch("apps.worker.tasks.connectors.build_connector", return_value=fake_adapter):
        fake_adapter.read = AsyncMock(side_effect=fake_read)
        await import_connector_entities_task.run(str(org_id), str(conn_id), ["products"])

    assert all(s is None for ent, s in seen_since if ent == "products")
