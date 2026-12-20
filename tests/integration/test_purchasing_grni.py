"""Real-DB tests for Purchasing GRNI accounting (no double-counting of Inventory/AP)."""

from datetime import date
from decimal import Decimal
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select

from apps.api.main import app
from packages.auth.tokens import create_access_token
from packages.database.core import AsyncSessionLocal
from packages.database.models import Organization, OrganizationMember, Product, User, Vendor, Warehouse
from packages.database.models.erp.accounting import Account, AccountType, EntryStatus, JournalEntry, JournalLine
from packages.database.tenant_context import set_tenant_context
from packages.erp import ledger

pytestmark = pytest.mark.asyncio


async def _org_headers(role: str = "owner"):
    org_id, user_id = uuid4(), uuid4()
    email = f"grni-{uuid4().hex[:8]}@example.com"
    async with AsyncSessionLocal() as session:
        session.add(Organization(id=org_id, name="GRNI Org", slug=f"grni-{uuid4().hex[:8]}"))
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
        session.add(OrganizationMember(organization_id=org_id, user_id=user_id, role=role))
        await session.commit()
    token = create_access_token(user_id=user_id, email=email, org_id=org_id, role=role)
    return org_id, user_id, {"Authorization": f"Bearer {token}"}


async def _balances(org_id):
    async with AsyncSessionLocal() as session:
        await set_tenant_context(session, org_id)
        rows = (
            await session.execute(
                select(
                    Account.system_role,
                    Account.account_type,
                    func.coalesce(func.sum(JournalLine.debit - JournalLine.credit), 0),
                )
                .join(JournalLine, JournalLine.account_id == Account.id)
                .join(JournalEntry, JournalLine.entry_id == JournalEntry.id)
                .where(Account.organization_id == org_id, JournalEntry.status == EntryStatus.POSTED)
                .group_by(Account.system_role, Account.account_type)
            )
        ).all()
        out = {}
        for role, atype, dr_minus_cr in rows:
            val = Decimal(str(dr_minus_cr or 0))
            if atype not in (AccountType.ASSET, AccountType.EXPENSE):
                val = -val
            out[role] = val.quantize(Decimal("0.01"))
        return out


async def test_receipt_bill_payment_grni_no_double_counting_and_non_po_rent():
    org_id, _, h1 = await _org_headers("owner")
    _, _, h2 = org_id, None, None
    # Create a second owner so high-value approvals can work cleanly
    u2 = uuid4()
    e2 = f"grni2-{uuid4().hex[:8]}@example.com"
    async with AsyncSessionLocal() as session:
        await set_tenant_context(session, org_id)
        session.add(
            User(
                id=u2,
                organization_id=org_id,
                email=e2,
                password_hash="hashed",
                first_name="C",
                last_name="D",
                full_name="C D",
                is_active=True,
                is_verified=True,
            )
        )
        session.add(OrganizationMember(organization_id=org_id, user_id=u2, role="owner"))
        vendor = Vendor(organization_id=org_id, name="Acme Supplier", currency="USD")
        wh = Warehouse(organization_id=org_id, name="Main", code="M1")
        prod = Product(organization_id=org_id, sku="GRNI-1", name="Part", unit_price=Decimal("80"), cost_price=Decimal("40"))
        session.add_all([vendor, wh, prod])
        await session.commit()
        vid, wid, pid = str(vendor.id), str(wh.id), str(prod.id)
    h2 = {"Authorization": f"Bearer {create_access_token(user_id=u2, email=e2, org_id=org_id, role='owner')}"}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # 1. Create PO: 10 @ $40 = $400
        po_res = await client.post(
            "/api/v1/purchasing/orders",
            headers=h1,
            json={
                "vendor_id": vid,
                "po_number": "PO-GRNI-1",
                "order_date": date.today().isoformat(),
                "currency": "USD",
                "lines": [{"product_id": pid, "quantity": "10", "unit_cost": "40.00"}],
            },
        )
        assert po_res.status_code == 201, po_res.text
        po = po_res.json()
        po_id = po["id"]
        po_line_id = po["lines"][0]["id"]

        assert (await client.post(f"/api/v1/purchasing/orders/{po_id}/approve", headers=h2)).status_code == 200

        # 2. Receive 10 @ $40 -> Inventory 400, GRNI 400, Payable 0
        rec = await client.post(
            f"/api/v1/purchasing/orders/{po_id}/receipts",
            headers=h1,
            json={
                "purchase_order_id": po_id,
                "received_date": date.today().isoformat(),
                "lines": [{"po_line_id": po_line_id, "warehouse_id": wid, "quantity_received": "10"}],
            },
        )
        assert rec.status_code == 201, rec.text
        b1 = await _balances(org_id)
        assert b1[ledger.INVENTORY] == Decimal("400.00")
        assert b1[ledger.GRNI] == Decimal("400.00")
        assert b1.get(ledger.PAYABLE, Decimal("0.00")) == Decimal("0.00")

        # 3. PO Bill $400 + approve -> Inventory stays 400, GRNI drops to 0, Payable 400
        bill_res = await client.post(
            "/api/v1/purchasing/bills",
            headers=h1,
            json={
                "vendor_id": vid,
                "purchase_order_id": po_id,
                "bill_number": "BILL-GRNI-1",
                "bill_date": date.today().isoformat(),
                "due_date": date.today().isoformat(),
                "currency": "USD",
                "lines": [{"description": "Part", "quantity": "10", "unit_cost": "40.00", "po_line_id": po_line_id, "tax_rate": "0"}],
            },
        )
        assert bill_res.status_code == 201, bill_res.text
        bill_id = bill_res.json()["id"]
        assert (await client.post(f"/api/v1/purchasing/bills/{bill_id}/approve", headers=h2)).status_code == 200

        b2 = await _balances(org_id)
        assert b2[ledger.INVENTORY] == Decimal("400.00")
        assert b2[ledger.GRNI] == Decimal("0.00")
        assert b2[ledger.PAYABLE] == Decimal("400.00")

        # 4. Pay $400 -> Inventory 400, GRNI 0, Payable 0, Cash -400
        pay_res = await client.post(
            "/api/v1/purchasing/bills/payments",
            headers=h1,
            json={"bill_id": bill_id, "amount": "400.00", "payment_date": date.today().isoformat(), "method": "bank_transfer"},
        )
        assert pay_res.status_code == 201, pay_res.text
        b3 = await _balances(org_id)
        assert b3[ledger.INVENTORY] == Decimal("400.00")
        assert b3[ledger.GRNI] == Decimal("0.00")
        assert b3[ledger.PAYABLE] == Decimal("0.00")
        assert b3[ledger.CASH] == Decimal("-400.00")

        # 5. Non-PO Rent bill $900 ($800 net + $100 tax) -> Operating Expense 800, Input Tax 100, Stock Changes 0, Inventory stays 400
        rent_res = await client.post(
            "/api/v1/purchasing/bills",
            headers=h1,
            json={
                "vendor_id": vid,
                "bill_number": "RENT-1",
                "bill_date": date.today().isoformat(),
                "due_date": date.today().isoformat(),
                "currency": "USD",
                "lines": [{"description": "Office Rent", "quantity": "1", "unit_cost": "800.00", "tax_rate": "12.5"}],
            },
        )
        assert rent_res.status_code == 201, rent_res.text
        rent_id = rent_res.json()["id"]
        assert (await client.post(f"/api/v1/purchasing/bills/{rent_id}/approve", headers=h2)).status_code == 200
        b4 = await _balances(org_id)
        assert b4[ledger.OPERATING_EXPENSE] == Decimal("800.00")
        assert b4[ledger.PURCHASE_TAX] == Decimal("100.00")
        assert b4.get(ledger.STOCK_CHANGES, Decimal("0.00")) == Decimal("0.00")
        assert b4[ledger.INVENTORY] == Decimal("400.00")
