"""Tests for Item 9: AI tools return currency with every amount and AI POs set currency."""

from datetime import date, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from packages.agents.approval_service import execute_tool_action
from packages.agents.graph.tools.erp_tools import (
    tool_create_journal_entry,
    tool_create_purchase_order,
    tool_list_accounts,
    tool_list_invoices,
    tool_list_products,
    tool_list_purchase_orders,
    tool_list_sales_orders,
    tool_record_payment,
)
from packages.database.models import Organization
from packages.database.tenant_context import set_tenant_context
from packages.erp.repositories.accounting_repo import AccountingRepository
from packages.erp.repositories.inventory_repo import InventoryRepository
from packages.erp.repositories.purchasing_repo import PurchasingRepository
from packages.erp.repositories.sales_repo import SalesRepository
from tests.conftest import ASYNC_TEST_DB_URL


def _sf():
    engine = create_async_engine(ASYNC_TEST_DB_URL, echo=False)
    return engine, async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


@pytest.mark.asyncio
async def test_ai_tools_return_currency_and_po_sets_currency():
    org_id = uuid4()
    engine, sf = _sf()
    try:
        async with sf() as session:
            await set_tenant_context(session, org_id)
            session.add(Organization(id=org_id, name="Curr Tools", slug=f"ct-{org_id.hex[:8]}"))
            await session.flush()

            inv_repo = InventoryRepository(session)
            prod = await inv_repo.create_product(
                org_id,
                sku=f"EU-{uuid4().hex[:6]}",
                name="Euro Widget",
                unit_price=Decimal("200.00"),
                cost_price=Decimal("100.00"),
                currency="EUR",
            )
            sales_repo = SalesRepository(session)
            cust = await sales_repo.create_customer(org_id, name="Berlin GmbH", currency="EUR")
            so = await sales_repo.create_sales_order(
                org_id,
                customer_id=cust.id,
                order_number=f"SO-{uuid4().hex[:6]}",
                order_date=date.today(),
                currency="EUR",
                lines=[{"product_id": prod.id, "quantity": Decimal("2"), "unit_price": Decimal("200.00")}],
            )
            inv = await sales_repo.create_invoice(
                organization_id=org_id,
                invoice_number=f"INV-{uuid4().hex[:6]}",
                issue_date=date.today(),
                due_date=date.today() + timedelta(days=30),
                order_id=so.id,
                customer_id=cust.id,
                currency="EUR",
                lines=[{"description": "Widget", "quantity": 2, "unit_price": Decimal("200.00")}],
            )
            po_repo = PurchasingRepository(session)
            vendor = await po_repo.create_vendor(org_id, name="Munich Supply", currency="EUR")
            await po_repo.create_purchase_order(
                org_id,
                vendor_id=vendor.id,
                po_number=f"PO-{uuid4().hex[:6]}",
                order_date=date.today(),
                currency="EUR",
                lines=[{"product_id": prod.id, "quantity": 3, "unit_cost": Decimal("100.00")}],
            )
            acct_repo = AccountingRepository(session)
            from packages.database.models.erp.accounting import AccountType
            await acct_repo.create_account(org_id, code="1010", name="Euro Bank", account_type=AccountType.ASSET, currency="EUR")
            await session.commit()

        assert (await tool_list_products(org_id))[0]["currency"] == "EUR"
        assert (await tool_list_invoices(org_id))[0]["currency"] == "EUR"
        assert (await tool_list_sales_orders(org_id))[0]["currency"] == "EUR"
        assert (await tool_list_purchase_orders(org_id))[0]["currency"] == "EUR"
        assert (await tool_list_accounts(org_id))[0]["currency"] == "EUR"

        pay = await tool_record_payment(org_id, inv.id, 100.0)
        assert pay["currency"] == "EUR"

        po_prop = await tool_create_purchase_order(
            org_id, vendor.id, [{"product_id": str(prod.id), "quantity": 2, "unit_cost": 100.0}], currency="GBP"
        )
        assert po_prop["currency"] == "GBP"

        je_prop = await tool_create_journal_entry(org_id, "Test JE", [], currency="EUR")
        assert je_prop["currency"] == "EUR"

        async with sf() as session:
            await set_tenant_context(session, org_id)
            res = await execute_tool_action(
                session,
                org_id,
                "create_purchase_order",
                {
                    "vendor_id": str(vendor.id),
                    "currency": "GBP",
                    "lines": [{"product_id": str(prod.id), "quantity": 2, "unit_cost": 100.0}],
                },
            )
            assert res["currency"] == "GBP"
            from uuid import UUID
            created_po = await PurchasingRepository(session).get_purchase_order(UUID(res["po_id"]))
            assert created_po.currency == "GBP"
            await session.commit()
    finally:
        await engine.dispose()
