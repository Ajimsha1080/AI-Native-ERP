"""Tests for /dashboard/sales SalesOrderLine totals and multi-part import error cursor preservation."""

from datetime import date
from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient

from apps.api.main import app
from apps.worker.tasks.connectors import import_connector_entities_task
from packages.auth.tokens import create_access_token
from packages.database.core import AsyncSessionLocal
from packages.database.models import (
    Connector,
    ConnectorConfig,
    ConnectorStatus,
    Organization,
    OrganizationMember,
    Product,
    SyncStatus,
    User,
)
from packages.database.models.erp.sales import Customer, OrderStatus, SalesOrder, SalesOrderLine
from packages.database.tenant_context import set_tenant_context

pytestmark = pytest.mark.asyncio


async def _org_headers():
    org_id, user_id = uuid4(), uuid4()
    email = f"ds-{uuid4().hex[:8]}@example.com"
    async with AsyncSessionLocal() as session:
        session.add(Organization(id=org_id, name="DS Org", slug=f"ds-{uuid4().hex[:8]}"))
        await session.flush()
        await set_tenant_context(session, org_id)
        session.add(
            User(
                id=user_id,
                organization_id=org_id,
                email=email,
                password_hash="hashed",
                first_name="A",
                last_name="B",
                full_name="A B",
                is_active=True,
                is_verified=True,
            )
        )
        session.add(OrganizationMember(organization_id=org_id, user_id=user_id, role="owner"))
        await session.commit()
    token = create_access_token(user_id=user_id, email=email, org_id=org_id, role="owner")
    return org_id, {"Authorization": f"Bearer {token}"}


async def test_dashboard_sales_computes_order_totals_from_lines():
    org_id, headers = await _org_headers()
    async with AsyncSessionLocal() as session:
        await set_tenant_context(session, org_id)
        cust = Customer(organization_id=org_id, name="Acme Sales", currency="USD")
        prod = Product(organization_id=org_id, sku="DS-1", name="Widget", unit_price=Decimal("250.00"), cost_price=Decimal("100.00"))
        session.add_all([cust, prod])
        await session.flush()
        so = SalesOrder(
            organization_id=org_id,
            customer_id=cust.id,
            order_number="SO-DS-1",
            order_date=date(2026, 4, 1),
            status=OrderStatus.CONFIRMED,
            currency="USD",
        )
        session.add(so)
        await session.flush()
        session.add(
            SalesOrderLine(
                organization_id=org_id,
                order_id=so.id,
                product_id=prod.id,
                quantity=Decimal("3"),
                unit_price=Decimal("250.00"),
                line_total=Decimal("750.00"),
            )
        )
        await session.commit()

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        r = await client.get("/api/v1/dashboard/sales", headers=headers)
        assert r.status_code == 200, r.text
        data = r.json()
        assert data["kpis"][0]["value"] == "$750.00"
        assert data["opportunities"][0]["value"] == "$750.00"


async def test_import_part1_error_prevents_cursor_advance_after_part2():
    org_id, _ = await _org_headers()
    conn_id = uuid4()
    async with AsyncSessionLocal() as session:
        await set_tenant_context(session, org_id)
        session.add(
            Connector(
                id=conn_id,
                organization_id=org_id,
                name="Two Part Shop",
                slug=f"tp-{uuid4().hex[:6]}",
                type="erp",
                implementation_type="REST",
                provider="shopify",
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
                connection_details={"shop_domain": "tp.myshopify.com", "access_token": "tok"},
                is_valid=True,
            )
        )
        await session.commit()

    # Part 1: 1 bad row (empty title) + has_more via page_info cursor across 20 pages
    page_counter = {"n": 0}

    def make_adapter(part: int):
        ad = MagicMock()
        ad.credentials = {"shop_domain": "tp.myshopify.com", "access_token": "tok"}
        ad.disconnect = AsyncMock()
        ad.last_next_page_info = None

        async def read(entity, query=None):
            page_counter["n"] += 1
            if part == 1:
                if page_counter["n"] == 1:
                    ad.last_next_page_info = "P2"
                    return [{"id": 1, "title": "", "variants": [{"sku": "BAD-1", "price": "10.00"}]}]
                if page_counter["n"] <= 20:
                    ad.last_next_page_info = f"P{page_counter['n'] + 1}"
                    return [{"id": page_counter["n"], "title": f"OK {page_counter['n']}", "variants": [{"sku": f"OK-{page_counter['n']}", "price": "10.00"}]}]
                return []
            # Part 2: clean page, no more pages
            ad.last_next_page_info = None
            return [{"id": 99, "title": "Final", "variants": [{"sku": "OK-99", "price": "10.00"}]}]

        ad.read = AsyncMock(side_effect=read)
        return ad

    with patch("apps.worker.tasks.connectors.build_connector", return_value=make_adapter(1)), \
         patch("apps.worker.tasks.connectors.import_connector_entities_task.delay"):
        r1 = await import_connector_entities_task.run(str(org_id), str(conn_id), ["products"])
        assert r1["status"] == "partial"
        assert r1["failed"] == 1

    with patch("apps.worker.tasks.connectors.build_connector", return_value=make_adapter(2)):
        r2 = await import_connector_entities_task.run(str(org_id), str(conn_id), ["products"])
        assert r2["failed"] == 0

    async with AsyncSessionLocal() as session:
        await set_tenant_context(session, org_id)
        conn = await session.get(Connector, conn_id)
        cursors = (conn.meta_data or {}).get("last_import_at") or {}
        # Because part 1 had an error, last_import_at["products"] MUST NOT have advanced!
        assert "products" not in cursors
