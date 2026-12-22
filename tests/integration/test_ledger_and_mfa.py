"""Accounting postings, approvals of entries made by people, and the second login factor."""

import time
from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import patch
from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient

from apps.api.main import app
from packages.auth import mfa
from packages.config.settings import settings
from tests.conftest import member_token

API = "/api/v1"
TODAY = date.today().isoformat()


@pytest.fixture
async def client():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
        yield http


async def login(role="owner", org_id=None):
    org_id = org_id or uuid4()
    return org_id, {"Authorization": f"Bearer {await member_token(uuid4(), org_id, role)}"}


async def send(client, method, path, headers, expected=200, /, **json):
    response = await client.request(method, f"{API}{path}", headers=headers, json=json or None)
    assert response.status_code == expected, f"{method} {path}: {response.status_code} {response.text}"
    return response.json()


async def balances(client, headers, currency="USD"):
    """Balance of each account by name; debits are positive."""
    tables = {t["currency"]: t for t in await send(client, "GET", "/accounting/trial-balance", headers)}
    if currency not in tables:
        return {}
    table = tables[currency]
    assert Decimal(table["total_debit"]) == Decimal(table["total_credit"])
    return {a["name"]: Decimal(a["debit"]) - Decimal(a["credit"]) for a in table["accounts"]}


async def make_goods(client, headers, cost=4):
    product = await send(client, "POST", "/inventory/products", headers, 201,
                         sku="B-1", name="Bolt", unit_price=10, cost_price=cost)
    warehouse = await send(client, "POST", "/inventory/warehouses", headers, 201, name="Main", code="M")
    return product["id"], warehouse["id"]


def invoice(number, price, **extra):
    return {"invoice_number": number, "issue_date": TODAY, "due_date": TODAY,
            "lines": [{"description": "Work", "quantity": 1, "unit_price": price, **extra}]}


async def test_buying_and_selling_reaches_the_ledger(client):
    _, headers = await login()
    product, warehouse = await make_goods(client, headers)
    vendor = (await send(client, "POST", "/purchasing/vendors", headers, 201, name="Supplier"))["id"]
    customer = (await send(client, "POST", "/sales/customers", headers, 201, name="Buyer"))["id"]

    order = await send(client, "POST", "/purchasing/orders", headers, 201, vendor_id=vendor, po_number="PO-1",
                       order_date=TODAY, lines=[{"product_id": product, "quantity": 10, "unit_cost": 4}])
    receipt = {"purchase_order_id": order["id"], "received_date": TODAY, "lines": [
        {"po_line_id": order["lines"][0]["id"], "quantity_received": 10, "warehouse_id": warehouse}]}
    path = f"/purchasing/orders/{order['id']}"
    await send(client, "POST", f"{path}/receipts", headers, 422, **receipt)  # not approved yet
    assert (await send(client, "POST", f"{path}/approve", headers))["status"] == "sent"
    await send(client, "POST", f"{path}/approve", headers, 422)
    await send(client, "POST", f"{path}/receipts", headers, 201, **receipt)
    assert await balances(client, headers) == {"Inventory": 40, "Goods received not invoiced": -40}

    sale = await send(client, "POST", "/sales/orders", headers, 201, customer_id=customer, order_number="SO-1",
                      order_date=TODAY, lines=[{"product_id": product, "quantity": 3, "unit_price": 10}])
    path = f"/sales/orders/{sale['id']}"
    await send(client, "POST", f"{path}/ship", headers, 422, warehouse_id=warehouse)  # not confirmed yet
    await send(client, "POST", f"{path}/confirm", headers)
    assert (await send(client, "POST", f"{path}/ship", headers, warehouse_id=warehouse))["status"] == "shipped"
    await send(client, "POST", f"{path}/ship", headers, 422, warehouse_id=warehouse)
    await send(client, "POST", f"{path}/cancel", headers, 422)
    assert (await send(client, "POST", f"{path}/deliver", headers))["status"] == "delivered"
    levels = await send(client, "GET", "/inventory/stock/levels", headers)
    assert [Decimal(level["quantity_on_hand"]) for level in levels] == [7]

    bill = await send(client, "POST", "/sales/invoices", headers, 201, order_id=sale["id"], **invoice("I-1", 30, tax_rate=19))
    assert (Decimal(bill["total_amount"]), Decimal(bill["tax_amount"])) == (Decimal("35.70"), Decimal("5.70"))
    assert bill["customer_id"] == customer
    assert "Accounts receivable" not in await balances(client, headers)  # a draft is not booked
    await send(client, "POST", f"/sales/invoices/{bill['id']}/send", headers)
    await send(client, "POST", f"/sales/invoices/{bill['id']}/send", headers, 422)
    payment = {"invoice_id": bill["id"], "payment_date": TODAY, "method": "card"}
    await send(client, "POST", "/sales/payments", headers, 201, amount=5, **payment)
    await send(client, "POST", f"/sales/invoices/{bill['id']}/void", headers, 422)  # has a payment
    await send(client, "POST", "/sales/payments", headers, 201, amount="30.70", **payment)
    assert await balances(client, headers) == {
        "Cash and bank": Decimal("35.70"), "Accounts receivable": 0, "Inventory": 28, "Goods received not invoiced": -40,
        "Sales tax payable": Decimal("-5.70"), "Sales revenue": -30, "Cost of goods sold": 12,
    }
    income = (await send(client, "GET", "/accounting/income-statement", headers))[0]
    assert Decimal(income["net_income"]) == 18
    sheet = (await send(client, "GET", "/accounting/balance-sheet", headers))[0]
    assert Decimal(sheet["total_assets"]) == Decimal(sheet["total_liabilities"]) + Decimal(sheet["total_equity"])
    listed = (await send(client, "GET", "/sales/invoices", headers))[0]
    assert listed["status"] == "paid" and len(listed["lines"]) == 1 and len(listed["payments"]) == 2


async def test_a_shipment_without_stock_changes_nothing(client):
    _, headers = await login()
    product, warehouse = await make_goods(client, headers)
    customer = (await send(client, "POST", "/sales/customers", headers, 201, name="Buyer"))["id"]
    sale = await send(client, "POST", "/sales/orders", headers, 201, customer_id=customer, order_number="SO-1",
                      order_date=TODAY, lines=[{"product_id": product, "quantity": 3, "unit_price": 10}])
    await send(client, "POST", f"/sales/orders/{sale['id']}/confirm", headers)
    await send(client, "POST", f"/sales/orders/{sale['id']}/ship", headers, 422, warehouse_id=warehouse)
    assert (await send(client, "GET", "/sales/orders", headers))[0]["status"] == "confirmed"
    assert await balances(client, headers) == {}


async def test_void_reverses_and_currencies_stay_apart(client):
    _, headers = await login()
    bill = await send(client, "POST", "/sales/invoices", headers, 201, currency="EUR", **invoice("I-1", 50))
    await send(client, "POST", f"/sales/invoices/{bill['id']}/send", headers)
    assert (await balances(client, headers, "EUR"))["Accounts receivable (EUR)"] == 50
    assert await balances(client, headers, "USD") == {}
    assert (await send(client, "POST", f"/sales/invoices/{bill['id']}/void", headers))["status"] == "void"
    assert set((await balances(client, headers, "EUR")).values()) == {0}
    await send(client, "POST", "/sales/payments", headers, 422,
               invoice_id=bill["id"], amount=1, payment_date=TODAY, method="card")


async def test_closed_periods(client):
    org_id, owner = await login()
    _, admin = await login("admin", org_id)
    _, outsider = await login()
    yesterday = (date.today() - timedelta(days=1)).isoformat()
    await send(client, "POST", "/accounting/close", admin, 422, through=TODAY)
    await send(client, "POST", "/accounting/close", admin, through=yesterday)
    old = {**invoice("I-1", 50), "issue_date": yesterday}
    bill = await send(client, "POST", "/sales/invoices", owner, 201, **old)
    await send(client, "POST", f"/sales/invoices/{bill['id']}/send", owner, 422)
    assert (await client.post(f"{API}/accounting/close", headers=admin, json={})).status_code == 403
    other = await send(client, "POST", "/sales/invoices", outsider, 201, **old)
    await send(client, "POST", f"/sales/invoices/{other['id']}/send", outsider)  # other tenants are not affected
    assert (await client.post(f"{API}/accounting/close", headers=owner, json={})).status_code == 200
    await send(client, "POST", f"/sales/invoices/{bill['id']}/send", owner)


async def test_journal_entry_can_be_reversed_once(client):
    _, headers = await login()
    _, outsider = await login()
    a, b = [
        (await send(client, "POST", "/accounting/accounts", headers, 201, code=c, name=n, account_type=t))["id"]
        for c, n, t in (("1000", "Petty cash", "asset"), ("3000", "Capital", "equity"))
    ]
    entry = await send(client, "POST", "/accounting/journal-entries", headers, 201, entry_date=TODAY, description="Start",
                       lines=[{"account_id": a, "debit": 100}, {"account_id": b, "credit": 100}])
    assert len(entry["lines"]) == 2
    path = f"/accounting/journal-entries/{entry['id']}"
    await send(client, "POST", f"{path}/reverse", headers, 422, entry_date=TODAY)
    await send(client, "POST", f"{path}/post", headers)
    await send(client, "POST", f"{path}/reverse", outsider, 404, entry_date=TODAY)
    reversal = await send(client, "POST", f"{path}/reverse", headers, 201, entry_date=TODAY)
    await send(client, "POST", f"{path}/reverse", headers, 422, entry_date=TODAY)
    await send(client, "POST", f"/accounting/journal-entries/{reversal['id']}/reverse", headers, 422, entry_date=TODAY)
    assert await balances(client, headers) == {"Petty cash": 0, "Capital": 0}
    # The tenant already uses code 1000, so the automatic account gets another one
    bill = await send(client, "POST", "/sales/invoices", headers, 201, **invoice("I-1", 5))
    await send(client, "POST", "/sales/payments", headers, 201, invoice_id=bill["id"], amount=5, payment_date=TODAY, method="card")
    codes = {x["code"] for x in await send(client, "GET", "/accounting/accounts", headers)}
    assert {"1000", "1000-USD"} <= codes


async def test_second_person_above_the_limit(client):
    org_id, owner = await login()
    _, colleague = await login("manager", org_id)
    product, warehouse = await make_goods(client, owner)
    assert (await client.patch(f"{API}/organizations/{org_id}", headers=colleague, json={"direct_approval_limit": 9})).status_code == 403
    await send(client, "PATCH", f"/organizations/{org_id}", owner, direct_approval_limit=100)

    bill = await send(client, "POST", "/sales/invoices", owner, 201, **invoice("I-1", 5000))
    payment = {"invoice_id": bill["id"], "payment_date": TODAY, "method": "wire", "reference": "T-77"}
    await send(client, "POST", "/sales/payments", owner, 201, amount=100, **payment)
    waiting = await send(client, "POST", "/sales/payments", owner, 202, amount=4900, **payment)
    assert len((await send(client, "GET", "/sales/invoices", owner))[0]["payments"]) == 1
    await send(client, "POST", f"/approvals/{waiting['action_id']}/approve", owner, 403)
    # The person who entered it and one approver are two people
    assert (await send(client, "POST", f"/approvals/{waiting['action_id']}/approve", colleague))["status"] == "executed"
    paid = (await send(client, "GET", "/sales/invoices", owner))[0]
    assert paid["status"] == "paid" and {p["reference"] for p in paid["payments"]} == {"T-77"}

    stock = {"product_id": product, "warehouse_id": warehouse, "movement_type": "adjustment"}
    await send(client, "POST", "/inventory/stock/adjust", owner, delta=25, **stock)
    await send(client, "POST", "/inventory/stock/adjust", owner, 202, delta=-25.5, **stock)
    assert (await balances(client, owner))["Inventory"] == 100

    vendor = (await send(client, "POST", "/purchasing/vendors", owner, 201, name="Supplier"))["id"]
    order = await send(client, "POST", "/purchasing/orders", owner, 201, vendor_id=vendor, po_number="PO-1",
                       order_date=TODAY, lines=[{"product_id": product, "quantity": 100, "unit_cost": 4}])
    await send(client, "POST", f"/purchasing/orders/{order['id']}/approve", owner, 422)
    await send(client, "POST", f"/purchasing/orders/{order['id']}/approve", colleague)


async def test_agents_cannot_claim_to_be_a_person(client):
    """A large proposal of an agent still needs two approvers, whatever its arguments say."""
    from packages.agents.approval_service import propose_state_changing_action
    from packages.database.core import AsyncSessionLocal
    from packages.database.tenant_context import set_tenant_context

    org_id, owner = await login()
    _, colleague = await login("manager", org_id)
    bill = await send(client, "POST", "/sales/invoices", owner, 201, **invoice("I-1", 5000))
    async with AsyncSessionLocal() as session:
        await set_tenant_context(session, org_id)
        action = await propose_state_changing_action(
            session, org_id, "record_payment",
            {"invoice_id": bill["id"], "amount": 5000, "approval_level": "entered_by_person"},
        )
    first = await send(client, "POST", f"/approvals/{action.id}/approve", colleague)
    assert first["status"] == "pending_second_approval"


async def test_leave_is_decided_once(client):
    _, headers = await login()
    employee = await send(client, "POST", "/hr/employees", headers, 201, first_name="A", last_name="B", hire_date=TODAY)
    leaves = [
        (await send(client, "POST", "/hr/leave-requests", headers, 201, employee_id=employee["id"],
                    leave_type="annual", start_date=TODAY, end_date=TODAY))["id"]
        for _ in range(2)
    ]
    assert (await send(client, "POST", f"/hr/leave-requests/{leaves[0]}/reject", headers, reason="Busy"))["status"] == "rejected"
    await send(client, "POST", f"/hr/leave-requests/{leaves[0]}/approve", headers, 422)
    assert (await send(client, "POST", f"/hr/leave-requests/{leaves[1]}/approve", headers))["status"] == "approved"


def test_totp_matches_the_rfc_vectors():
    secret = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"  # RFC 6238 appendix B, last six digits
    for moment, code in ((59, "287082"), (1111111109, "081804"), (20000000000, "353130")):
        assert mfa.code_at(secret, moment // 30) == code


async def test_second_login_factor(client):
    email, password = f"{uuid4().hex}@example.com", "Correct-Horse-7-Battery"
    registered = await send(client, "POST", "/auth/register", {}, 201, email=email, password=password,
                            organization_name="MFA Ltd", first_name="A", last_name="B")
    assert registered
    account = {"email": email, "password": password}
    headers = {"Authorization": f"Bearer {(await send(client, 'POST', '/auth/login', {}, **account))['access_token']}"}

    await send(client, "POST", "/auth/mfa/setup", headers, 403, password="wrong")
    secret = (await send(client, "POST", "/auth/mfa/setup", headers, password=password))["secret"]
    await send(client, "POST", "/auth/login", {}, **account)  # not enabled before the first code
    counter = int(time.time()) // 30
    wrong = str((int(mfa.code_at(secret, counter)) + 1) % 10**6).zfill(6)
    with patch("packages.auth.mfa.time.time", return_value=counter * 30):
        await send(client, "POST", "/auth/mfa/enable", headers, 422, code=wrong)
        codes = (await send(client, "POST", "/auth/mfa/enable", headers, code=mfa.code_at(secret, counter)))["recovery_codes"]
        assert len(set(codes)) == 10
        assert (await send(client, "GET", "/auth/me", headers))["mfa_enabled"] is True

        refused = await client.post(f"{API}/auth/login", json=account)
        assert refused.status_code == 401 and refused.headers["X-MFA-Required"] == "true"
        bad = await client.post(f"{API}/auth/login", json={**account, "password": "wrong"})
        assert "X-MFA-Required" not in bad.headers  # says nothing about the account
        await send(client, "POST", "/auth/login", {}, 401, **account, otp=mfa.code_at(secret, counter))  # used already
        await send(client, "POST", "/auth/login", {}, **account, otp=mfa.code_at(secret, counter + 1))
        await send(client, "POST", "/auth/login", {}, **account, otp=codes[0])
        await send(client, "POST", "/auth/login", {}, 401, **account, otp=codes[0])
        for _ in range(4):
            await send(client, "POST", "/auth/login", {}, 401, **account, otp="000000")
        await send(client, "POST", "/auth/login", {}, 429, **account, otp=codes[1])


async def test_admin_can_reset_the_second_factor(client):
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import create_async_engine
    from tests.conftest import ASYNC_TEST_DB_URL

    org_id, owner = await login()
    member = uuid4()
    await member_token(member, org_id, "viewer")
    engine = create_async_engine(ASYNC_TEST_DB_URL)
    async with engine.begin() as conn:
        await conn.execute(text("SELECT set_config('app.tenant_id', :o, true)"), {"o": str(org_id)})
        await conn.execute(text("UPDATE users SET mfa_enabled = true WHERE id = :id"), {"id": member})
    await engine.dispose()
    _, outsider = await login()
    _, manager = await login("manager", org_id)
    await send(client, "POST", f"/users/{member}/mfa/reset", outsider, 404)
    await send(client, "POST", f"/users/{member}/mfa/reset", manager, 403)
    await send(client, "POST", f"/users/{member}/mfa/reset", owner)
    users = (await send(client, "GET", "/users", owner))["items"]
    assert not any(u["mfa_enabled"] for u in users) and UUID(users[0]["id"])


def test_mfa_issuer_is_set():
    assert settings.mfa_issuer in mfa.provisioning_uri(mfa.new_secret(), "a@example.com", settings.mfa_issuer).replace("%20", " ")
