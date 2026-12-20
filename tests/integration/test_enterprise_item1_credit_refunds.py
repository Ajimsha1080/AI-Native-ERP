"""Tests for Item 1: credit note & refund validation, balances, aging, dashboard, AI tools, 2nd-person approval."""

from datetime import date, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from apps.api.main import app
from packages.agents.graph.tools.erp_tools import tool_pending_invoices, tool_revenue_summary
from packages.database.models import ActionStatus, Organization
from packages.database.models.erp.sales import InvoiceStatus
from packages.database.tenant_context import set_tenant_context
from packages.erp.repositories.sales_repo import SalesRepository
from packages.erp.validation import ErpValidationError
from tests.conftest import ASYNC_TEST_DB_URL, member_token


def _session_factory():
    engine = create_async_engine(ASYNC_TEST_DB_URL, echo=False)
    return engine, async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


async def _seed_invoice(session: AsyncSession, org_id, total: Decimal, currency: str = "USD"):
    repo = SalesRepository(session)
    cust = await repo.create_customer(org_id, name=f"Cust-{uuid4().hex[:6]}", currency=currency)
    inv = await repo.create_invoice(
        organization_id=org_id,
        invoice_number=f"INV-{uuid4().hex[:8]}",
        issue_date=date.today(),
        due_date=date.today() + timedelta(days=30),
        customer_id=cust.id,
        currency=currency,
        lines=[{"description": "Widget", "quantity": Decimal("1"), "unit_price": total, "tax_rate": Decimal("0")}],
    )
    inv = await repo.issue_invoice(org_id, inv.id)
    return cust, inv


@pytest.mark.asyncio
async def test_credit_note_caps_and_currency_match():
    org_id = uuid4()
    engine, sf = _session_factory()
    try:
        async with sf() as session:
            await set_tenant_context(session, org_id)
            session.add(Organization(id=org_id, name="CN Test", slug=f"cn-{org_id.hex[:8]}"))
            await session.flush()
            cust, inv = await _seed_invoice(session, org_id, Decimal("500.00"), "USD")
            repo = SalesRepository(session)

            # Different currency rejected
            with pytest.raises(ErpValidationError, match="[Cc]urrency"):
                await repo.create_credit_note(
                    organization_id=org_id,
                    credit_note_number=f"CN-{uuid4().hex[:6]}",
                    issue_date=date.today(),
                    customer_id=cust.id,
                    invoice_id=inv.id,
                    currency="EUR",
                    lines=[{"description": "Mismatch", "quantity": 1, "unit_price": Decimal("100.00")}],
                )

            # Exceeding invoice total rejected
            with pytest.raises(ErpValidationError, match="[Ee]xceed"):
                await repo.create_credit_note(
                    organization_id=org_id,
                    credit_note_number=f"CN-{uuid4().hex[:6]}",
                    issue_date=date.today(),
                    customer_id=cust.id,
                    invoice_id=inv.id,
                    currency="USD",
                    lines=[{"description": "Too big", "quantity": 1, "unit_price": Decimal("500.01")}],
                )

            # Two credit notes totaling <= 500 allowed; third pushing past 500 rejected
            cn1 = await repo.create_credit_note(
                organization_id=org_id,
                credit_note_number=f"CN-{uuid4().hex[:6]}",
                issue_date=date.today(),
                customer_id=cust.id,
                invoice_id=inv.id,
                currency="USD",
                lines=[{"description": "Part 1", "quantity": 1, "unit_price": Decimal("300.00")}],
            )
            await repo.issue_credit_note(org_id, cn1.id)

            with pytest.raises(ErpValidationError, match="[Ee]xceed"):
                await repo.create_credit_note(
                    organization_id=org_id,
                    credit_note_number=f"CN-{uuid4().hex[:6]}",
                    issue_date=date.today(),
                    customer_id=cust.id,
                    invoice_id=inv.id,
                    currency="USD",
                    lines=[{"description": "Over", "quantity": 1, "unit_price": Decimal("250.00")}],
                )
            await session.commit()
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_refund_cannot_exceed_amount_paid_on_invoice():
    org_id = uuid4()
    engine, sf = _session_factory()
    try:
        async with sf() as session:
            await set_tenant_context(session, org_id)
            session.add(Organization(id=org_id, name="Ref Cap", slug=f"ref-{org_id.hex[:8]}"))
            await session.flush()
            cust, inv = await _seed_invoice(session, org_id, Decimal("500.00"), "USD")
            repo = SalesRepository(session)

            # Customer paid $400 on a $500 invoice, then credited $200 -> max refundable = 400 + 200 - 500 = $100
            await repo.record_payment(org_id, inv.id, Decimal("400.00"), date.today(), "wire")

            # Issued credit note for $200
            cn = await repo.create_credit_note(
                organization_id=org_id,
                credit_note_number=f"CN-{uuid4().hex[:6]}",
                issue_date=date.today(),
                customer_id=cust.id,
                invoice_id=inv.id,
                currency="USD",
                lines=[{"description": "Return", "quantity": 1, "unit_price": Decimal("200.00")}],
            )
            await repo.issue_credit_note(org_id, cn.id)

            # Refunding $180 > $100 max refundable must fail
            with pytest.raises(ErpValidationError, match="paid"):
                await repo.record_refund(org_id, cn.id, Decimal("180.00"), date.today(), "wire")

            # Refunding $100 <= $100 max refundable succeeds
            ref = await repo.record_refund(org_id, cn.id, Decimal("100.00"), date.today(), "wire")
            assert ref.amount == Decimal("100.00")

            # Refunding another $60 would exceed refundable balance -> fail
            with pytest.raises(ErpValidationError, match="paid"):
                await repo.record_refund(org_id, cn.id, Decimal("60.00"), date.today(), "wire")
            await session.commit()
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_issued_credit_note_reduces_balance_everywhere():
    org_id = uuid4()
    mgr_id = uuid4()
    engine, sf = _session_factory()
    try:
        async with sf() as session:
            await set_tenant_context(session, org_id)
            session.add(Organization(id=org_id, name="AR Bal", slug=f"arbal-{org_id.hex[:8]}"))
            await session.flush()
            cust, inv = await _seed_invoice(session, org_id, Decimal("1000.00"), "USD")
            repo = SalesRepository(session)
            await repo.record_payment(org_id, inv.id, Decimal("200.00"), date.today(), "wire")
            cn = await repo.create_credit_note(
                organization_id=org_id,
                credit_note_number=f"CN-{uuid4().hex[:6]}",
                issue_date=date.today(),
                customer_id=cust.id,
                invoice_id=inv.id,
                currency="USD",
                lines=[{"description": "Discount", "quantity": 1, "unit_price": Decimal("300.00")}],
            )
            await repo.issue_credit_note(org_id, cn.id)
            await session.commit()

        # Check aging report: 1000 - 200 paid - 300 credit = 500
        async with sf() as session:
            await set_tenant_context(session, org_id)
            repo = SalesRepository(session)
            aging = await repo.ar_aging_report(org_id)
            assert Decimal(aging["by_currency"]["USD"]["total"]) == Decimal("500.00")

            # Overpayment > 500 rejected
            with pytest.raises(ErpValidationError, match="exceeds"):
                await repo.record_payment(org_id, inv.id, Decimal("500.01"), date.today(), "wire")

        # Check AI tools
        pending = await tool_pending_invoices(org_id)
        assert len(pending) == 1
        assert Decimal(str(pending[0]["outstanding"])) == Decimal("500.00")
        summary = await tool_revenue_summary(org_id)
        usd = next(r for r in summary["by_currency"] if r["currency"] == "USD")
        assert Decimal(str(usd["outstanding"])) == Decimal("500.00")

        # Check dashboard /finance
        token = await member_token(mgr_id, org_id, "manager")
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            resp = await client.get("/api/v1/dashboard/finance", headers={"Authorization": f"Bearer {token}"})
            assert resp.status_code == 200
            data = resp.json()
            assert Decimal(str(data["by_currency"]["USD"]["accounts_receivable"])) == Decimal("500.00")

        # Paying remaining 500 marks invoice PAID
        async with sf() as session:
            await set_tenant_context(session, org_id)
            repo = SalesRepository(session)
            await repo.record_payment(org_id, inv.id, Decimal("500.00"), date.today(), "wire")
            inv_after = await repo.get_invoice(inv.id, reread=True)
            assert inv_after.status == InvoiceStatus.PAID
            await session.commit()
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_refund_second_person_approval_rules():
    org_id = uuid4()
    mgr1_id = uuid4()
    mgr2_id = uuid4()
    engine, sf = _session_factory()
    try:
        async with sf() as session:
            await set_tenant_context(session, org_id)
            session.add(
                Organization(
                    id=org_id,
                    name="Ref Approval",
                    slug=f"refapp-{org_id.hex[:8]}",
                    direct_approval_limit=Decimal("100.00"),
                )
            )
            await session.flush()
            cust, inv = await _seed_invoice(session, org_id, Decimal("500.00"), "USD")
            repo = SalesRepository(session)
            await repo.record_payment(org_id, inv.id, Decimal("500.00"), date.today(), "wire")

            cn_with_inv = await repo.create_credit_note(
                organization_id=org_id,
                credit_note_number=f"CNI-{uuid4().hex[:6]}",
                issue_date=date.today(),
                customer_id=cust.id,
                invoice_id=inv.id,
                currency="USD",
                lines=[{"description": "Inv CN", "quantity": 1, "unit_price": Decimal("250.00")}],
            )
            await repo.issue_credit_note(org_id, cn_with_inv.id)

            cn_no_inv = await repo.create_credit_note(
                organization_id=org_id,
                credit_note_number=f"CNN-{uuid4().hex[:6]}",
                issue_date=date.today(),
                customer_id=cust.id,
                invoice_id=None,
                currency="USD",
                lines=[{"description": "Standalone CN", "quantity": 1, "unit_price": Decimal("50.00")}],
            )
            await repo.issue_credit_note(org_id, cn_no_inv.id)
            await session.commit()

        tok1 = await member_token(mgr1_id, org_id, "manager")
        tok2 = await member_token(mgr2_id, org_id, "manager")
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # 1) Linked refund below limit ($50 <= $100) executes directly (201)
            r1 = await client.post(
                "/api/v1/sales/refunds",
                headers={"Authorization": f"Bearer {tok1}"},
                json={
                    "credit_note_id": str(cn_with_inv.id),
                    "amount": "50.00",
                    "refund_date": date.today().isoformat(),
                    "method": "wire",
                },
            )
            assert r1.status_code == 201, r1.text

            # 2) Linked refund above limit ($150 > $100) requires 2nd person (202)
            r2 = await client.post(
                "/api/v1/sales/refunds",
                headers={"Authorization": f"Bearer {tok1}"},
                json={
                    "credit_note_id": str(cn_with_inv.id),
                    "amount": "150.00",
                    "refund_date": date.today().isoformat(),
                    "method": "wire",
                },
            )
            assert r2.status_code == 202, r2.text

            # 3) Refund WITHOUT an invoice ALWAYS requires 2nd person, even for $1.00
            r3 = await client.post(
                "/api/v1/sales/refunds",
                headers={"Authorization": f"Bearer {tok1}"},
                json={
                    "credit_note_id": str(cn_no_inv.id),
                    "amount": "1.00",
                    "refund_date": date.today().isoformat(),
                    "method": "wire",
                },
            )
            assert r3.status_code == 202, r3.text
            action_id = r3.json()["action_id"]

            # 4) Second manager approves -> executes refund
            r_app = await client.post(
                f"/api/v1/approvals/{action_id}/approve",
                headers={"Authorization": f"Bearer {tok2}"},
            )
            assert r_app.status_code == 200, r_app.text
            assert r_app.json()["status"] == ActionStatus.EXECUTED.value
    finally:
        await engine.dispose()
