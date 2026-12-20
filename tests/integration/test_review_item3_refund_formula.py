"""Tests for review Item 3: refund cap = max(0, paid + issued credits - invoice total - earlier refunds) and invoice settlement."""

from datetime import date, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from packages.database.models import Organization
from packages.database.models.erp.sales import InvoiceStatus
from packages.database.tenant_context import set_tenant_context
from packages.erp.repositories.sales_repo import SalesRepository
from packages.erp.validation import ErpValidationError
from tests.conftest import ASYNC_TEST_DB_URL


def _sf():
    engine = create_async_engine(ASYNC_TEST_DB_URL, echo=False)
    return engine, async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


@pytest.mark.asyncio
async def test_refund_cap_100_paid_60_credited_50_allows_only_10_and_settles_invoice():
    org_id = uuid4()
    engine, sf = _sf()
    try:
        async with sf() as session:
            await set_tenant_context(session, org_id)
            session.add(Organization(id=org_id, name="Refund Formula", slug=f"rf-{org_id.hex[:8]}"))
            await session.flush()

            repo = SalesRepository(session)
            cust = await repo.create_customer(org_id, name="Cust")
            inv = await repo.create_invoice(
                organization_id=org_id,
                invoice_number=f"INV-RF-{uuid4().hex[:6]}",
                issue_date=date.today(),
                due_date=date.today() + timedelta(days=30),
                customer_id=cust.id,
                currency="USD",
                lines=[{"description": "Item", "quantity": 1, "unit_price": Decimal("100.00")}],
            )
            inv = await repo.issue_invoice(org_id, inv.id)
            await repo.record_payment(org_id, inv.id, Decimal("60.00"), date.today(), "wire")

            cn = await repo.create_credit_note(
                organization_id=org_id,
                credit_note_number=f"CN-RF-{uuid4().hex[:6]}",
                issue_date=date.today(),
                customer_id=cust.id,
                invoice_id=inv.id,
                currency="USD",
                lines=[{"description": "Credit", "quantity": 1, "unit_price": Decimal("50.00")}],
            )
            await repo.issue_credit_note(org_id, cn.id)

            # Invoice 100 settled by paid 60 + credited 50 -> must no longer be SENT
            inv_after = await repo.get_invoice(inv.id, reread=True)
            assert inv_after.status == InvoiceStatus.PAID, f"Expected PAID, got {inv_after.status}"

            # Refunding 50 (or 11) must fail — only 10 is owed!
            with pytest.raises(ErpValidationError, match="10"):
                await repo.record_refund(org_id, cn.id, Decimal("50.00"), date.today(), "wire")
            with pytest.raises(ErpValidationError, match="10"):
                await repo.record_refund(org_id, cn.id, Decimal("10.01"), date.today(), "wire")

            # Refunding exactly 10 succeeds
            ref = await repo.record_refund(org_id, cn.id, Decimal("10.00"), date.today(), "wire")
            assert ref.amount == Decimal("10.00")

            # Any further refund fails (0 remaining refundable)
            with pytest.raises(ErpValidationError, match="0"):
                await repo.record_refund(org_id, cn.id, Decimal("0.01"), date.today(), "wire")
            await session.commit()
    finally:
        await engine.dispose()
