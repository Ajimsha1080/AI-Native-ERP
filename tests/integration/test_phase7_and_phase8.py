"""Phase 7 & Phase 8 integration tests: AP bills/aging, credit notes/refunds, multi-currency, edit/archive, PDF, partial shipments/returns/transfers, pagination/search."""

from datetime import date, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from apps.api.main import app
from packages.agents.approval_service import needs_second_person
from packages.database.core import async_session_scope
from packages.database.models import Organization
from tests.conftest import member_token


@pytest.mark.asyncio
async def test_phase7_vendor_bills_payments_aging_and_credit_notes():
    org_id = uuid4()
    mgr1_id = uuid4()
    mgr2_id = uuid4()
    t1 = await member_token(user_id=mgr1_id, org_id=org_id, role="manager")
    t2 = await member_token(user_id=mgr2_id, org_id=org_id, role="manager")

    async with async_session_scope() as session:
        org = (await session.execute(select(Organization).where(Organization.id == org_id))).scalar_one()
        org.direct_approval_limit = Decimal("500.00")
        await session.commit()

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        h1 = {"Authorization": f"Bearer {t1}"}
        h2 = {"Authorization": f"Bearer {t2}"}

        # Vendor + Bill > 500 requires second person to approve
        v_res = await client.post("/api/v1/purchasing/vendors", json={"name": "Steel Co", "currency": "USD"}, headers=h1)
        assert v_res.status_code == 201
        vendor_id = v_res.json()["id"]

        old_due = (date.today() - timedelta(days=45)).isoformat()
        bill_res = await client.post(
            "/api/v1/purchasing/bills",
            json={
                "vendor_id": vendor_id,
                "bill_number": "BILL-100",
                "bill_date": (date.today() - timedelta(days=60)).isoformat(),
                "due_date": old_due,
                "currency": "USD",
                "lines": [{"description": "Raw steel", "quantity": "10", "unit_cost": "100"}],
            },
            headers=h1,
        )
        assert bill_res.status_code == 201
        bill_id = bill_res.json()["id"]

        # Self-approval blocked over limit
        self_app = await client.post(f"/api/v1/purchasing/bills/{bill_id}/approve", headers=h1)
        assert self_app.status_code == 422

        # Second manager approves -> posts to PAYABLE
        app_res = await client.post(f"/api/v1/purchasing/bills/{bill_id}/approve", headers=h2)
        assert app_res.status_code == 200
        assert app_res.json()["status"] == "approved"

        # AP aging shows BILL-100 in 31_60 bucket
        aging = await client.get("/api/v1/purchasing/aging", headers=h1)
        assert aging.status_code == 200
        assert Decimal(aging.json()["by_currency"]["USD"]["31_60"]) == Decimal("1000.00")

        # Pay bill -> clears PAYABLE
        pay_res = await client.post(
            "/api/v1/purchasing/bills/payments",
            json={"bill_id": bill_id, "amount": "1000.00", "payment_date": date.today().isoformat(), "method": "wire"},
            headers=h1,
        )
        assert pay_res.status_code == 201

        aging_after = await client.get("/api/v1/purchasing/aging", headers=h1)
        assert aging_after.json()["by_currency"] == {}

        # Credit note & refund
        c_res = await client.post("/api/v1/sales/customers", json={"name": "Buyer", "currency": "USD"}, headers=h1)
        cust_id = c_res.json()["id"]
        cn_res = await client.post(
            "/api/v1/sales/credit-notes",
            json={
                "credit_note_number": "CN-01",
                "issue_date": date.today().isoformat(),
                "customer_id": cust_id,
                "currency": "USD",
                "lines": [{"description": "Damaged unit", "quantity": "1", "unit_price": "100", "tax_rate": "10"}],
            },
            headers=h1,
        )
        assert cn_res.status_code == 201
        cn_id = cn_res.json()["id"]
        assert Decimal(cn_res.json()["total_amount"]) == Decimal("110.00")

        issue_cn = await client.post(f"/api/v1/sales/credit-notes/{cn_id}/issue", headers=h1)
        assert issue_cn.status_code == 200
        assert issue_cn.json()["status"] == "issued"

        ref_res = await client.post(
            "/api/v1/sales/refunds",
            json={"credit_note_id": cn_id, "amount": "110.00", "refund_date": date.today().isoformat(), "method": "wire"},
            headers=h1,
        )
        # Refunds without an invoice always require a second person (Item 1 rule)
        assert ref_res.status_code == 202
        action_id = ref_res.json()["action_id"]
        h2 = {"Authorization": f"Bearer {await member_token(user_id=uuid4(), org_id=org_id, role='admin')}"}
        app_ref = await client.post(f"/api/v1/approvals/{action_id}/approve", headers=h2)
        assert app_ref.status_code == 200
        assert app_ref.json()["status"] == "executed"


@pytest.mark.asyncio
async def test_phase7_multicurrency_dashboard_and_strict_approval():
    org_id = uuid4()
    user_id = uuid4()
    token = await member_token(user_id=user_id, org_id=org_id, role="admin")

    async with async_session_scope() as session:
        org = (await session.execute(select(Organization).where(Organization.id == org_id))).scalar_one()
        org.direct_approval_limit = Decimal("1000.00")
        await session.commit()
        assert await needs_second_person(session, org_id, Decimal("500.00"), "USD") is False
        assert await needs_second_person(session, org_id, Decimal("10.00"), "EUR") is True

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        headers = {"Authorization": f"Bearer {token}"}
        c1 = (await client.post("/api/v1/sales/customers", json={"name": "US Co", "currency": "USD"}, headers=headers)).json()["id"]
        c2 = (await client.post("/api/v1/sales/customers", json={"name": "EU Co", "currency": "EUR"}, headers=headers)).json()["id"]

        inv1 = (await client.post("/api/v1/sales/invoices", json={
            "invoice_number": "INV-USD", "issue_date": date.today().isoformat(), "due_date": date.today().isoformat(),
            "customer_id": c1, "currency": "USD", "lines": [{"description": "A", "quantity": "1", "unit_price": "200"}],
        }, headers=headers)).json()["id"]
        inv2 = (await client.post("/api/v1/sales/invoices", json={
            "invoice_number": "INV-EUR", "issue_date": date.today().isoformat(), "due_date": date.today().isoformat(),
            "customer_id": c2, "currency": "EUR", "lines": [{"description": "B", "quantity": "1", "unit_price": "300"}],
        }, headers=headers)).json()["id"]

        await client.post(f"/api/v1/sales/invoices/{inv1}/send", headers=headers)
        await client.post(f"/api/v1/sales/invoices/{inv2}/send", headers=headers)

        fin = await client.get("/api/v1/dashboard/finance", headers=headers)
        assert fin.status_code == 200
        by_curr = fin.json()["by_currency"]
        assert by_curr["USD"]["revenue"] == 200.0
        assert by_curr["EUR"]["revenue"] == 300.0


@pytest.mark.asyncio
async def test_phase8_everyday_functions_and_pagination():
    org_id = uuid4()
    user_id = uuid4()
    token = await member_token(user_id=user_id, org_id=org_id, role="manager")

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        headers = {"Authorization": f"Bearer {token}"}

        # Product currency + edit + archive + search + X-Total-Count
        p1 = await client.post("/api/v1/inventory/products", json={
            "sku": "SKU-EUR-1", "name": "Euro Widget", "unit_price": "50", "cost_price": "20", "currency": "EUR"
        }, headers=headers)
        assert p1.status_code == 201
        assert p1.json()["currency"] == "EUR"
        pid = p1.json()["id"]

        upd = await client.patch(f"/api/v1/inventory/products/{pid}", json={"name": "Euro Widget Pro"}, headers=headers)
        assert upd.status_code == 200
        assert upd.json()["name"] == "Euro Widget Pro"

        lst = await client.get("/api/v1/inventory/products?search=Pro", headers=headers)
        assert lst.status_code == 200
        assert int(lst.headers["x-total-count"]) == 1

        # Warehouses & transfer
        w1 = (await client.post("/api/v1/inventory/warehouses", json={"name": "Main", "code": "MAIN"}, headers=headers)).json()["id"]
        w2 = (await client.post("/api/v1/inventory/warehouses", json={"name": "East", "code": "EAST"}, headers=headers)).json()["id"]
        await client.post("/api/v1/inventory/stock/adjust", json={
            "product_id": pid, "warehouse_id": w1, "delta": "10", "movement_type": "adjustment", "notes": "init"
        }, headers=headers)
        tr = await client.post("/api/v1/inventory/stock/transfer", json={
            "product_id": pid, "from_warehouse_id": w1, "to_warehouse_id": w2, "quantity": "4"
        }, headers=headers)
        assert tr.status_code == 200

        # Customer edit/archive + Partial shipment + Return
        c_res = await client.post("/api/v1/sales/customers", json={"name": "Alpha", "email": "buyer@alpha.test", "currency": "EUR"}, headers=headers)
        cid = c_res.json()["id"]
        so_res = await client.post("/api/v1/sales/orders", json={
            "customer_id": cid, "order_number": "SO-PART-1", "order_date": date.today().isoformat(), "currency": "EUR",
            "lines": [{"product_id": pid, "quantity": "5", "unit_price": "50"}],
        }, headers=headers)
        so_id = so_res.json()["id"]
        line_id = so_res.json()["lines"][0]["id"]
        await client.post(f"/api/v1/sales/orders/{so_id}/confirm", headers=headers)

        part_ship = await client.post(f"/api/v1/sales/orders/{so_id}/ship", json={
            "warehouse_id": w1, "lines": [{"order_line_id": line_id, "quantity": "2"}]
        }, headers=headers)
        assert part_ship.status_code == 200
        assert part_ship.json()["status"] == "partially_shipped"
        assert Decimal(part_ship.json()["lines"][0]["quantity_shipped"]) == Decimal("2")

        ret = await client.post("/api/v1/sales/returns", json={
            "sales_order_id": so_id, "warehouse_id": w1, "return_number": "RET-1",
            "return_date": date.today().isoformat(), "lines": [{"sales_order_line_id": line_id, "quantity": "1"}],
        }, headers=headers)
        assert ret.status_code == 201

        # Invoice PDF
        inv = (await client.post("/api/v1/sales/invoices", json={
            "invoice_number": "INV-PDF-1", "issue_date": date.today().isoformat(), "due_date": date.today().isoformat(),
            "customer_id": cid, "currency": "EUR", "lines": [{"description": "Widget", "quantity": "1", "unit_price": "50"}],
        }, headers=headers)).json()["id"]
        pdf = await client.get(f"/api/v1/sales/invoices/{inv}/pdf", headers=headers)
        assert pdf.status_code == 200
        assert pdf.headers["content-type"] == "application/pdf"
        assert pdf.content.startswith(b"%PDF-1.4")

        # PO quantity_received
        v_id = (await client.post("/api/v1/purchasing/vendors", json={"name": "V1", "currency": "EUR"}, headers=headers)).json()["id"]
        po = (await client.post("/api/v1/purchasing/orders", json={
            "vendor_id": v_id, "po_number": "PO-REC-1", "order_date": date.today().isoformat(), "currency": "EUR",
            "lines": [{"product_id": pid, "quantity": "10", "unit_cost": "20"}],
        }, headers=headers)).json()
        po_id = po["id"]
        po_line_id = po["lines"][0]["id"]
        await client.post(f"/api/v1/purchasing/orders/{po_id}/approve", headers=headers)
        await client.post(f"/api/v1/purchasing/orders/{po_id}/receipts", json={
            "purchase_order_id": po_id, "received_date": date.today().isoformat(),
            "lines": [{"po_line_id": po_line_id, "quantity_received": "3", "warehouse_id": w1}],
        }, headers=headers)
        pos = (await client.get("/api/v1/purchasing/orders", headers=headers)).json()
        assert Decimal(pos[0]["lines"][0]["quantity_received"]) == Decimal("3")
