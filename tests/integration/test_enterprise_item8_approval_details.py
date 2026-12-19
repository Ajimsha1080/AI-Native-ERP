"""Tests for Item 8: approvals show names (vendor, product, warehouse, invoice), line items, qty, price, currency, reason."""

from datetime import date, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from apps.api.main import app
from packages.agents.approval_service import propose_state_changing_action
from packages.database.tenant_context import set_tenant_context
from packages.erp.repositories.inventory_repo import InventoryRepository
from packages.erp.repositories.purchasing_repo import PurchasingRepository
from packages.erp.repositories.sales_repo import SalesRepository
from tests.conftest import ASYNC_TEST_DB_URL, member_token


def _sf():
    engine = create_async_engine(ASYNC_TEST_DB_URL, echo=False)
    return engine, async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


@pytest.mark.asyncio
async def test_approvals_show_names_line_items_currency_and_reason():
    org_id = uuid4()
    mgr_id = uuid4()
    engine, sf = _sf()
    try:
        tok = await member_token(mgr_id, org_id, "manager")
        async with sf() as session:
            await set_tenant_context(session, org_id)

            inv_repo = InventoryRepository(session)
            wh = await inv_repo.create_warehouse(org_id, name="Rotterdam Depot", code=f"R-{uuid4().hex[:4]}")
            prod = await inv_repo.create_product(
                org_id,
                sku=f"SKU-{uuid4().hex[:6]}",
                name="Hydraulic Valve",
                unit_price=Decimal("250.00"),
                cost_price=Decimal("120.00"),
                currency="EUR",
            )
            po_repo = PurchasingRepository(session)
            vendor = await po_repo.create_vendor(org_id, name="Krupp Industrial GmbH")

            sales_repo = SalesRepository(session)
            cust = await sales_repo.create_customer(org_id, name="Nordic Corp", currency="EUR")
            inv = await sales_repo.create_invoice(
                organization_id=org_id,
                invoice_number="INV-EU-2026-42",
                issue_date=date.today(),
                due_date=date.today() + timedelta(days=30),
                customer_id=cust.id,
                currency="EUR",
                lines=[{"description": "Valve", "quantity": 1, "unit_price": Decimal("500.00")}],
            )

            await propose_state_changing_action(
                session,
                org_id,
                "create_purchase_order",
                {
                    "vendor_id": str(vendor.id),
                    "warehouse_id": str(wh.id),
                    "currency": "EUR",
                    "reason": "Restock critical valve inventory",
                    "lines": [{"product_id": str(prod.id), "quantity": 5, "unit_cost": "120.00"}],
                },
                requested_by_id=mgr_id,
                description="Restock critical valve inventory",
            )
            await propose_state_changing_action(
                session,
                org_id,
                "record_payment",
                {
                    "invoice_id": str(inv.id),
                    "amount": "500.00",
                    "currency": "EUR",
                    "notes": "Customer wire settled",
                },
                requested_by_id=mgr_id,
                description="Customer wire settled",
            )
            await session.commit()

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            r_queue = await client.get("/api/v1/actions/approvals-queue", headers={"Authorization": f"Bearer {tok}"})
            assert r_queue.status_code == 200
            items = r_queue.json()
            po_item = next(i for i in items if i["title"] == "create_purchase_order")
            assert po_item["currency"] == "EUR"
            assert po_item["vendor_name"] == "Krupp Industrial GmbH"
            assert po_item["warehouse_name"] == "Rotterdam Depot"
            assert po_item["reason"] == "Restock critical valve inventory"
            assert len(po_item["line_items"]) == 1
            assert po_item["line_items"][0]["product_name"] == "Hydraulic Valve"
            assert po_item["line_items"][0]["quantity"] == 5.0
            assert po_item["line_items"][0]["unit_price"] == 120.0

            pay_item = next(i for i in items if i["title"] == "record_payment")
            assert pay_item["invoice_number"] == "INV-EU-2026-42"
            assert pay_item["currency"] == "EUR"

            r_appr = await client.get("/api/v1/approvals", headers={"Authorization": f"Bearer {tok}"})
            assert r_appr.status_code == 200
            appr_items = r_appr.json()
            appr_po = next(i for i in appr_items if i["tool_name"] == "create_purchase_order")
            assert appr_po["display_details"]["vendor_name"] == "Krupp Industrial GmbH"
            assert appr_po["display_details"]["currency"] == "EUR"
    finally:
        await engine.dispose()
