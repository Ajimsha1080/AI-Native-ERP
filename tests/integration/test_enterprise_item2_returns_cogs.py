"""Tests for Item 2: customer returns post Inventory/COGS at shipped unit cost and prevent over-returning."""

from datetime import date
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import selectinload

from packages.database.models import Organization
from packages.database.models.erp.accounting import Account, JournalEntry
from packages.database.models.erp.inventory import MovementType
from packages.database.tenant_context import set_tenant_context
from packages.erp import ledger
from packages.erp.repositories.inventory_repo import InventoryRepository
from packages.erp.repositories.sales_repo import SalesRepository
from packages.erp.services.sales_service import SalesService
from packages.erp.validation import ErpValidationError
from tests.conftest import ASYNC_TEST_DB_URL


def _sf():
    engine = create_async_engine(ASYNC_TEST_DB_URL, echo=False)
    return engine, async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


@pytest.mark.asyncio
async def test_customer_return_posts_inventory_cogs_at_shipped_cost():
    org_id = uuid4()
    engine, sf = _sf()
    try:
        async with sf() as session:
            await set_tenant_context(session, org_id)
            session.add(Organization(id=org_id, name="Ret COGS", slug=f"ret-{org_id.hex[:8]}"))
            await session.flush()

            inv_repo = InventoryRepository(session)
            wh = await inv_repo.create_warehouse(org_id, name="Main", code=f"W-{uuid4().hex[:4]}")
            prod = await inv_repo.create_product(
                org_id,
                sku=f"SKU-{uuid4().hex[:6]}",
                name="Widget",
                unit_price=Decimal("100.00"),
                cost_price=Decimal("25.00"),
                currency="USD",
            )
            await inv_repo.adjust_stock(
                org_id, prod.id, wh.id, Decimal("20"), MovementType.RECEIPT, reference="INIT"
            )

            sales_repo = SalesRepository(session)
            cust = await sales_repo.create_customer(org_id, name="Acme")
            so = await sales_repo.create_sales_order(
                org_id,
                customer_id=cust.id,
                order_number=f"SO-{uuid4().hex[:6]}",
                order_date=date.today(),
                lines=[{"product_id": prod.id, "quantity": Decimal("10"), "unit_price": Decimal("100.00")}],
            )
            await session.commit()

        async with sf() as session:
            await set_tenant_context(session, org_id)
            svc = SalesService(session)
            await svc.confirm_sales_order(so.id)
            await svc.ship_sales_order(org_id, so.id, wh.id)
            so_loaded = await svc.repo.get_sales_order(so.id, reread=True)
            so_line_id = so_loaded.lines[0].id

        # Change product cost price AFTER shipping
        async with sf() as session:
            await set_tenant_context(session, org_id)
            inv_repo = InventoryRepository(session)
            p = await inv_repo.get_product(prod.id)
            p.cost_price = Decimal("40.00")
            await session.commit()

        # Return 4 units -> must post at 25.00 (total 100.00), NOT 40.00 (160.00)
        async with sf() as session:
            await set_tenant_context(session, org_id)
            svc = SalesService(session)
            ret = await svc.create_customer_return(
                organization_id=org_id,
                sales_order_id=so.id,
                warehouse_id=wh.id,
                return_number=f"RET-{uuid4().hex[:6]}",
                return_date=date.today(),
                lines=[{"sales_order_line_id": so_line_id, "quantity": Decimal("4")}],
                reason="Damaged packaging",
            )
            entry = (
                await session.execute(
                    select(JournalEntry)
                    .options(selectinload(JournalEntry.lines))
                    .where(
                        JournalEntry.organization_id == org_id,
                        JournalEntry.reference == f"return:{ret.id}:USD",
                    )
                )
            ).scalar_one_or_none()
            assert entry is not None, "Customer return did not post a journal entry!"
            accts = {
                a.id: a.name
                for a in (
                    await session.execute(select(Account).where(Account.organization_id == org_id))
                ).scalars().all()
            }
            debits = {accts[l.account_id]: l.debit for l in entry.lines if l.debit > 0}
            credits = {accts[l.account_id]: l.credit for l in entry.lines if l.credit > 0}
            assert debits == {ledger.SYSTEM_ACCOUNTS[ledger.INVENTORY][1]: Decimal("100.00")}
            assert credits == {ledger.SYSTEM_ACCOUNTS[ledger.COST_OF_SALES][1]: Decimal("100.00")}

            # Over-return (7 > 6 remaining shipped) must fail
            with pytest.raises(ErpValidationError, match="[Ee]xceed"):
                await svc.create_customer_return(
                    organization_id=org_id,
                    sales_order_id=so.id,
                    warehouse_id=wh.id,
                    return_number=f"RET-{uuid4().hex[:6]}",
                    return_date=date.today(),
                    lines=[{"sales_order_line_id": so_line_id, "quantity": Decimal("7")}],
                )
    finally:
        await engine.dispose()
