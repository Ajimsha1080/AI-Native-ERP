"""Failing tests first for Bugs 1-4 (bank upload/dedup/matching, asset schedule date, budget period & sign)."""

from datetime import date
from decimal import Decimal
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from apps.api.main import app
from packages.auth.tokens import create_access_token
from packages.database.core import AsyncSessionLocal
from packages.database.models import Account, EntryStatus, Organization, OrganizationMember, User
from packages.database.models.erp.accounting import AccountType, BankStatementLineRecord, JournalEntry, JournalLine
from packages.database.models.erp.sales import Customer, Invoice, InvoiceStatus, Payment
from packages.database.tenant_context import set_tenant_context

pytestmark = pytest.mark.asyncio


async def _org_headers():
    org_id, user_id = uuid4(), uuid4()
    email = f"acct-{uuid4().hex[:8]}@example.com"
    async with AsyncSessionLocal() as session:
        session.add(Organization(id=org_id, name="Bug14 Org", slug=f"b14-{uuid4().hex[:8]}"))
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


async def test_fixed_asset_schedule_includes_date_and_exact_field_names():
    _, headers = await _org_headers()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        r = await client.post(
            "/api/v1/accounting/fixed-assets",
            headers=headers,
            json={
                "name": "Laptop",
                "purchase_date": "2026-01-15",
                "cost": "1200.00",
                "salvage_value": "0.00",
                "useful_life_months": 3,
                "currency": "USD",
            },
        )
        assert r.status_code == 201, r.text
        asset_id = r.json()["id"]
        sched = await client.get(f"/api/v1/accounting/fixed-assets/{asset_id}/schedule", headers=headers)
        assert sched.status_code == 200
        rows = sched.json()["schedule"]
        assert len(rows) == 3
        for row in rows:
            assert "date" in row and row["date"]
            assert "accumulated_depreciation" in row
            assert "net_book_value" in row


async def test_budget_validates_period_and_account_and_filters_by_period_and_sign():
    org_id, headers = await _org_headers()
    async with AsyncSessionLocal() as session:
        await set_tenant_context(session, org_id)
        exp = Account(organization_id=org_id, code="5100", name="Rent", account_type=AccountType.EXPENSE, currency="USD")
        cash = Account(organization_id=org_id, code="1000", name="Cash", account_type=AccountType.ASSET, currency="USD")
        rev = Account(organization_id=org_id, code="4100", name="Sales", account_type=AccountType.REVENUE, currency="USD")
        session.add_all([exp, cash, rev])
        await session.flush()

        # In Q1 2026: Rent debit 300, Sales credit 1000
        je_q1 = JournalEntry(
            organization_id=org_id, entry_date=date(2026, 2, 10), description="Q1 rent", status=EntryStatus.POSTED
        )
        session.add(je_q1)
        await session.flush()
        session.add_all([
            JournalLine(organization_id=org_id, entry_id=je_q1.id, account_id=exp.id, debit=Decimal("300.00"), credit=Decimal("0")),
            JournalLine(organization_id=org_id, entry_id=je_q1.id, account_id=cash.id, debit=Decimal("0"), credit=Decimal("300.00")),
        ])
        je_rev = JournalEntry(
            organization_id=org_id, entry_date=date(2026, 2, 12), description="Q1 sales", status=EntryStatus.POSTED
        )
        session.add(je_rev)
        await session.flush()
        session.add_all([
            JournalLine(organization_id=org_id, entry_id=je_rev.id, account_id=cash.id, debit=Decimal("1000.00"), credit=Decimal("0")),
            JournalLine(organization_id=org_id, entry_id=je_rev.id, account_id=rev.id, debit=Decimal("0"), credit=Decimal("1000.00")),
        ])
        # Out of period (Q2 2026): Rent debit 500 -> MUST NOT count for 2026-Q1
        je_q2 = JournalEntry(
            organization_id=org_id, entry_date=date(2026, 5, 1), description="Q2 rent", status=EntryStatus.POSTED
        )
        session.add(je_q2)
        await session.flush()
        session.add_all([
            JournalLine(organization_id=org_id, entry_id=je_q2.id, account_id=exp.id, debit=Decimal("500.00"), credit=Decimal("0")),
            JournalLine(organization_id=org_id, entry_id=je_q2.id, account_id=cash.id, debit=Decimal("0"), credit=Decimal("500.00")),
        ])
        # Credit-normal reversal on expense (-100) -> net expense in Q1 is 200, NOT abs(-100)
        je_cred = JournalEntry(
            organization_id=org_id, entry_date=date(2026, 3, 1), description="Rent refund", status=EntryStatus.POSTED
        )
        session.add(je_cred)
        await session.flush()
        session.add_all([
            JournalLine(organization_id=org_id, entry_id=je_cred.id, account_id=cash.id, debit=Decimal("100.00"), credit=Decimal("0")),
            JournalLine(organization_id=org_id, entry_id=je_cred.id, account_id=exp.id, debit=Decimal("0"), credit=Decimal("100.00")),
        ])
        await session.commit()

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        bad_period = await client.post(
            "/api/v1/accounting/budgets",
            headers=headers,
            json={"account_code": "5100", "period": "Q1-2026", "currency": "USD", "amount": "500.00"},
        )
        assert bad_period.status_code == 422, bad_period.text

        bad_acct = await client.post(
            "/api/v1/accounting/budgets",
            headers=headers,
            json={"account_code": "9999", "period": "2026-Q1", "currency": "USD", "amount": "500.00"},
        )
        assert bad_acct.status_code == 422, bad_acct.text

        assert (await client.post(
            "/api/v1/accounting/budgets",
            headers=headers,
            json={"account_code": "5100", "period": "2026-Q1", "currency": "USD", "amount": "500.00"},
        )).status_code == 201
        assert (await client.post(
            "/api/v1/accounting/budgets",
            headers=headers,
            json={"account_code": "4100", "period": "2026-Q1", "currency": "USD", "amount": "800.00"},
        )).status_code == 201

        var = (await client.get("/api/v1/accounting/budgets/variance?period=2026-Q1", headers=headers)).json()
        by_code = {r["account_code"]: r for r in var}
        assert by_code["5100"]["budgeted"] == "500.00"
        assert by_code["5100"]["actual"] == "200.00"
        assert by_code["4100"]["actual"] == "1000.00"


async def test_bank_import_dedup_identical_rows_and_match_validation():
    org_id, headers = await _org_headers()
    async with AsyncSessionLocal() as session:
        await set_tenant_context(session, org_id)
        cust = Customer(organization_id=org_id, name="Acme", currency="USD")
        session.add(cust)
        await session.flush()
        inv = Invoice(
            organization_id=org_id,
            customer_id=cust.id,
            invoice_number="INV-B4-1",
            issue_date=date(2026, 2, 1),
            due_date=date(2026, 2, 28),
            status=InvoiceStatus.PAID,
            currency="USD",
            total_amount=Decimal("200.00"),
            tax_amount=Decimal("0.00"),
        )
        session.add(inv)
        await session.flush()
        pay = Payment(
            organization_id=org_id,
            invoice_id=inv.id,
            amount=Decimal("200.00"),
            payment_date=date(2026, 2, 5),
            method="bank_transfer",
        )
        session.add(pay)
        await session.commit()
        pay_id = str(pay.id)

    csv_text = (
        "date,description,amount,currency,reference\n"
        "2026-02-05,Coffee Fee,-15.00,USD,FEE\n"
        "2026-02-05,Wire In,200.00,USD,W1\n"
        "2026-02-05,Wire In,200.00,USD,W1\n"
    )
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # First upload: 3 rows kept (including the 2 identical Wire In lines); only 1 matches pay_id!
        r1 = await client.post(
            "/api/v1/accounting/bank-statements/upload",
            headers=headers,
            json={"csv_text": csv_text, "auto_match": True},
        )
        assert r1.status_code == 201, r1.text
        d1 = r1.json()
        assert d1["imported"] == 3
        assert d1["auto_matched"] == 1

        # Second upload of the exact same file: 0 new rows imported
        r2 = await client.post(
            "/api/v1/accounting/bank-statements/upload",
            headers=headers,
            json={"csv_text": csv_text, "auto_match": True},
        )
        assert r2.status_code == 201, r2.text
        assert r2.json()["imported"] == 0

        lines = d1["lines"]
        neg_line = next(l for l in lines if Decimal(l["amount"]) < 0)
        unmatched_pos = next(l for l in lines if Decimal(l["amount"]) > 0 and not l["matched_payment_id"])

        # Manual match on negative (money-out) line -> 422
        m_neg = await client.post(
            f"/api/v1/accounting/bank-statements/{neg_line['id']}/match",
            headers=headers,
            json={"payment_id": pay_id},
        )
        assert m_neg.status_code == 422, m_neg.text

        # Manual match to already-matched payment -> 409
        m_dup = await client.post(
            f"/api/v1/accounting/bank-statements/{unmatched_pos['id']}/match",
            headers=headers,
            json={"payment_id": pay_id},
        )
        assert m_dup.status_code == 409, m_dup.text

    async with AsyncSessionLocal() as session:
        await set_tenant_context(session, org_id)
        db_lines = (
            await session.execute(select(BankStatementLineRecord).where(BankStatementLineRecord.organization_id == org_id))
        ).scalars().all()
        assert len(db_lines) == 3
        assert sum(1 for l in db_lines if l.matched_payment_id is not None) == 1
