"""Export, erasure and daily maintenance of organizations."""

from datetime import date, datetime, timedelta, timezone
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import create_async_engine

from apps.api.main import app
from apps.worker.tasks.cleanup import erase_closed_organizations_task, mark_overdue_invoices_task
from packages.database.core import AsyncSessionLocal
from packages.database.models import Organization
from packages.database.tenant_context import set_tenant_context
from tests.conftest import ASYNC_TEST_DB_URL, member_token

API = "/api/v1"
TODAY = date.today().isoformat()


@pytest.fixture
async def client():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
        yield http


async def fill(client, name):
    """An organization with rows in tables that refer to each other."""
    org_id = uuid4()
    headers = {"Authorization": f"Bearer {await member_token(uuid4(), org_id, 'owner')}"}

    async def post(path, **body):
        response = await client.post(f"{API}{path}", headers=headers, json=body)
        assert response.status_code in (200, 201), f"{path}: {response.text}"
        return response.json()

    product = await post("/inventory/products", sku="P", name=name, unit_price=10, cost_price=4)
    warehouse = await post("/inventory/warehouses", name="Main", code="M")
    vendor = await post("/purchasing/vendors", name="Supplier")
    customer = await post("/sales/customers", name=f"Customer of {name}")
    order = await post("/purchasing/orders", vendor_id=vendor["id"], po_number="PO", order_date=TODAY,
                       lines=[{"product_id": product["id"], "quantity": 5, "unit_cost": 4}])
    await post(f"/purchasing/orders/{order['id']}/approve")
    await post(f"/purchasing/orders/{order['id']}/receipts", purchase_order_id=order["id"], received_date=TODAY, lines=[
        {"po_line_id": order["lines"][0]["id"], "quantity_received": 5, "warehouse_id": warehouse["id"]}])
    sale = await post("/sales/orders", customer_id=customer["id"], order_number="SO", order_date=TODAY,
                      lines=[{"product_id": product["id"], "quantity": 1, "unit_price": 10}])
    old = (date.today() - timedelta(days=5)).isoformat()
    bill = await post("/sales/invoices", invoice_number="I", issue_date=old, due_date=old, order_id=sale["id"],
                      lines=[{"description": "Goods", "quantity": 1, "unit_price": 10}])
    await post(f"/sales/invoices/{bill['id']}/send")
    void = await post("/sales/invoices", invoice_number="V", issue_date=TODAY, due_date=TODAY,
                      lines=[{"description": "Goods", "quantity": 1, "unit_price": 10}])
    await post(f"/sales/invoices/{void['id']}/send")
    await post(f"/sales/invoices/{void['id']}/void")  # a reversing entry refers to its original
    department = await post("/hr/departments", name="Ops", code="O")
    await post("/hr/employees", first_name="A", last_name="B", hire_date=TODAY, department_id=department["id"])
    await post("/workflows", name="Daily", steps=[{"name": "One", "prompt": "Summarize"}])
    await post("/agents", name="Helper", slug="helper", type="finance")
    return org_id, headers, bill["id"]


async def rows_left(org_id):
    """Rows per table that still belong to the organization, read as the database owner."""
    engine = create_async_engine(ASYNC_TEST_DB_URL)
    found = {}
    async with engine.connect() as conn:
        await conn.execute(text("SELECT set_config('app.tenant_id', :o, false)"), {"o": str(org_id)})
        tables = (
            await conn.execute(
                text(
                    "SELECT table_name FROM information_schema.columns c JOIN information_schema.tables t "
                    "USING (table_schema, table_name) WHERE table_schema = 'public' "
                    "AND column_name = 'organization_id' AND table_type = 'BASE TABLE'"
                )
            )
        ).scalars().all()
        for table in tables:
            count = (
                await conn.execute(text(f"SELECT count(*) FROM {table} WHERE organization_id = :o"), {"o": org_id})
            ).scalar_one()
            if count:
                found[table] = count
    await engine.dispose()
    return found


async def backdate_request(org_id, days):
    async with AsyncSessionLocal() as session:
        await set_tenant_context(session, org_id)
        organization = (await session.execute(select(Organization).where(Organization.id == org_id))).scalar_one()
        requested = datetime.now(timezone.utc) - timedelta(days=days)
        organization.settings = {**(organization.settings or {}), "deleted_at": requested.isoformat()}
        await session.commit()


async def test_export_is_complete_and_has_no_secrets(client):
    org_id, headers, _ = await fill(client, "Export product")
    _, _, _ = await fill(client, "Other tenant product")
    response = await client.get(f"{API}/compliance/export", headers=headers)
    assert response.status_code == 200
    data = response.json()["data"]
    assert set(await rows_left(org_id)) - {"audit_events"} <= set(data)
    assert {"workflow_steps", "journal_lines", "payments", "stock_movements"} & set(data) >= {"journal_lines", "stock_movements"}
    assert "password_hash" not in response.text and "not-a-login" not in response.text
    assert "Other tenant product" not in response.text
    viewer = {"Authorization": f"Bearer {await member_token(uuid4(), org_id, 'viewer')}"}
    assert (await client.get(f"{API}/compliance/export", headers=viewer)).status_code == 403


async def test_closed_organization_is_erased_after_the_delay(client):
    org_id, headers, _ = await fill(client, "Doomed")
    other_id, other, _ = await fill(client, "Survivor")
    before = await rows_left(other_id)
    admin = {"Authorization": f"Bearer {await member_token(uuid4(), org_id, 'admin')}"}
    path = f"{API}/compliance/delete-account?confirm_text="
    assert (await client.post(f"{path}DELETE-MY-DATA", headers=admin)).status_code == 403
    assert (await client.post(f"{path}yes", headers=headers)).status_code == 400

    # An open organization is never erased, whatever its settings say
    await backdate_request(other_id, 90)
    response = await client.post(f"{path}DELETE-MY-DATA", headers=headers)
    assert response.status_code == 200 and response.json()["status"] == "scheduled"
    assert (await client.get(f"{API}/inventory/products", headers=headers)).status_code == 401

    await backdate_request(org_id, 29)
    await erase_closed_organizations_task()
    assert "journal_entries" in await rows_left(org_id)

    await backdate_request(org_id, 31)
    assert str(org_id) in (await erase_closed_organizations_task())["erased"]
    assert await rows_left(org_id) == {}
    assert await rows_left(other_id) == before
    assert (await client.get(f"{API}/inventory/products", headers=other)).status_code == 200


async def test_invoices_become_overdue(client):
    _, headers, invoice_id = await fill(client, "Late")
    await mark_overdue_invoices_task()
    invoices = {i["id"]: i["status"] for i in (await client.get(f"{API}/sales/invoices", headers=headers)).json()}
    assert invoices.pop(invoice_id) == "overdue"
    assert set(invoices.values()) == {"void"}
