"""Failing tests first for Bugs 8-10 (dashboard home counts, approval edit 422 on amount, stuck docs beat job)."""

from datetime import date, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient

from apps.api.main import app
from apps.worker.celery import celery_app
from packages.auth.tokens import create_access_token
from packages.database.core import AsyncSessionLocal
from packages.database.models import Action, ActionStatus, Agent, Organization, OrganizationMember, Product, User, Warehouse
from packages.database.models.erp.inventory import StockLevel
from packages.database.models.erp.sales import Customer, Invoice, InvoiceStatus
from packages.database.tenant_context import set_tenant_context


async def _make_org():
    org_id, user_id = uuid4(), uuid4()
    email = f"b89-{uuid4().hex[:8]}@example.com"
    async with AsyncSessionLocal() as session:
        session.add(Organization(id=org_id, name="B89 Org", slug=f"b89-{uuid4().hex[:8]}"))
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
    return org_id, user_id, {"Authorization": f"Bearer {token}"}


@pytest.mark.asyncio
async def test_dashboard_home_returns_real_summary_counts():
    org_id, _, headers = await _make_org()
    async with AsyncSessionLocal() as session:
        await set_tenant_context(session, org_id)
        cust = Customer(organization_id=org_id, name="Cust1", currency="USD")
        wh = Warehouse(organization_id=org_id, name="Main", code="WH1")
        prod = Product(organization_id=org_id, sku="LOW-1", name="Low Item", unit_price=Decimal("10"), cost_price=Decimal("5"))
        session.add_all([cust, wh, prod])
        await session.flush()
        session.add(StockLevel(organization_id=org_id, product_id=prod.id, warehouse_id=wh.id, quantity_on_hand=Decimal("2"), reorder_point=Decimal("5")))
        session.add(
            Invoice(
                organization_id=org_id,
                customer_id=cust.id,
                invoice_number="OVD-1",
                issue_date=date.today() - timedelta(days=40),
                due_date=date.today() - timedelta(days=10),
                status=InvoiceStatus.SENT,
                currency="USD",
                total_amount=Decimal("100.00"),
                tax_amount=Decimal("0.00"),
            )
        )
        session.add(
            Action(
                organization_id=org_id,
                name="create_purchase_order",
                action_type="create",
                status=ActionStatus.APPROVAL_REQUIRED,
                action_data={"amount": 1500, "lines": []},
            )
        )
        session.add(Agent(organization_id=org_id, name="Test Agent", slug=f"agt-{uuid4().hex[:6]}", type="finance", status="active"))
        await session.commit()

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        r = await client.get("/api/v1/dashboard/home", headers=headers)
        assert r.status_code == 200, r.text
        d = r.json()
        assert d["pending_approvals"] == 1
        assert d["overdue_invoices"] == 1
        assert d["low_stock_count"] == 1
        assert d["active_agents"] >= 1


@pytest.mark.asyncio
async def test_update_action_rejects_direct_amount_for_line_based_actions():
    org_id, user_id, headers = await _make_org()
    async with AsyncSessionLocal() as session:
        await set_tenant_context(session, org_id)
        act = Action(
            organization_id=org_id,
            name="create_purchase_order",
            action_type="create",
            status=ActionStatus.APPROVAL_REQUIRED,
            requested_by_id=user_id,
            action_data={"lines": [{"product_id": str(uuid4()), "quantity": 2, "unit_price": 100.0}], "amount": 200.0},
        )
        session.add(act)
        await session.commit()
        act_id = str(act.id)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        r = await client.put(f"/api/v1/actions/{act_id}", headers=headers, json={"amount": "999.00"})
        assert r.status_code == 422, r.text


def test_stuck_documents_recovery_is_scheduled_in_celery_beat():
    tasks = {entry["task"] for entry in celery_app.conf.beat_schedule.values()}
    assert "knowledge.recover_all_stuck_documents" in tasks
