"""Integration tests for the final 10-bug pass (PO edit merge, 1250-product resumable import, old budgets, bank candidates, rate limits)."""

from datetime import date
from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select

from apps.api.main import app
from apps.worker.tasks.connectors import import_connector_entities_task
from packages.auth.tokens import create_access_token
from packages.database.core import AsyncSessionLocal
from packages.database.models import (
    Action,
    ActionStatus,
    Connector,
    ConnectorConfig,
    ConnectorStatus,
    Organization,
    OrganizationMember,
    Product,
    SyncStatus,
    User,
    Vendor,
)
from packages.database.models.erp.accounting import BankStatementLineRecord, Budget
from packages.database.models.erp.sales import Customer, Invoice, InvoiceStatus, Payment
from packages.database.tenant_context import set_tenant_context
from packages.security.rates import ENDPOINT_LIMITS

pytestmark = pytest.mark.asyncio


async def _org_user(role: str = "owner"):
    org_id, user_id = uuid4(), uuid4()
    email = f"u-{uuid4().hex[:8]}@example.com"
    async with AsyncSessionLocal() as session:
        session.add(Organization(id=org_id, name="F10 Org", slug=f"f10-{uuid4().hex[:8]}"))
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


async def test_po_edit_merges_fields_uses_unit_cost_and_rejects_zero():
    org_id, user_id, headers = await _org_user("owner")
    async with AsyncSessionLocal() as session:
        await set_tenant_context(session, org_id)
        vendor = Vendor(organization_id=org_id, name="Acme Vendor", currency="USD")
        prod = Product(organization_id=org_id, sku="PO-EDIT-1", name="Steel Rod", unit_price=Decimal("150"), cost_price=Decimal("100"))
        session.add_all([vendor, prod])
        await session.flush()
        act = Action(
            organization_id=org_id,
            name="create_purchase_order",
            action_type="create",
            status=ActionStatus.APPROVAL_REQUIRED,
            requested_by_id=user_id,
            estimated_cost=5000.0,
            action_data={
                "vendor_id": str(vendor.id),
                "currency": "USD",
                "notes": "Urgent restock",
                "amount": 5000.0,
                "lines": [{"product_id": str(prod.id), "quantity": 50, "unit_cost": 100.0}],
            },
        )
        session.add(act)
        await session.commit()
        act_id, vendor_id, prod_id = str(act.id), str(vendor.id), str(prod.id)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # Reject $0 / non-positive line cost
        r_bad = await client.put(
            f"/api/v1/actions/{act_id}",
            headers=headers,
            json={"action_data": {"lines": [{"product_id": prod_id, "quantity": 60, "unit_cost": 0}]}},
        )
        assert r_bad.status_code == 422, r_bad.text

        # Merge partial edit: 50 -> 60 units @ 100 = $6,000, vendor/currency/notes preserved!
        r_ok = await client.put(
            f"/api/v1/actions/{act_id}",
            headers=headers,
            json={"action_data": {"lines": [{"product_id": prod_id, "quantity": 60, "unit_price": 100}]}},
        )
        assert r_ok.status_code == 200, r_ok.text

    async with AsyncSessionLocal() as session:
        await set_tenant_context(session, org_id)
        updated = await session.get(Action, act_id)
        assert updated.estimated_cost == 6000.0
        assert updated.action_data["vendor_id"] == vendor_id
        assert updated.action_data["currency"] == "USD"
        assert updated.action_data["notes"] == "Urgent restock"
        assert updated.action_data["lines"][0]["quantity"] == 60.0
        assert updated.action_data["lines"][0]["unit_cost"] == 100.0


async def test_resumable_import_imports_all_1250_products_across_runs():
    org_id, _, _ = await _org_user("owner")
    conn_id = uuid4()
    async with AsyncSessionLocal() as session:
        await set_tenant_context(session, org_id)
        session.add(
            Connector(
                id=conn_id,
                organization_id=org_id,
                name="Big Store",
                slug=f"big-{uuid4().hex[:6]}",
                type="erp",
                implementation_type="REST",
                provider="shopify",
                status=ConnectorStatus.CONNECTED,
                is_active=True,
                current_sync_status=SyncStatus.IDLE,
            )
        )
        session.add(
            ConnectorConfig(
                connector_id=conn_id,
                name="default",
                config_type="credentials",
                connection_details={"shop_domain": "big.myshopify.com", "access_token": "tok"},
                is_valid=True,
            )
        )
        await session.commit()

    all_products = [
        {"id": i, "title": f"Prod {i}", "variants": [{"sku": f"BIG-{i}", "price": "10.00"}]}
        for i in range(1, 1251)
    ]

    def make_adapter():
        ad = MagicMock()
        ad.credentials = {"shop_domain": "big.myshopify.com", "access_token": "tok"}
        ad.disconnect = AsyncMock()
        ad.last_next_page_info = None

        async def read(entity, query=None):
            pi = (query or {}).get("page_info")
            offset = int(pi) if pi is not None else 0
            limit = int((query or {}).get("limit") or 50)
            batch = all_products[offset : offset + limit]
            next_off = offset + len(batch)
            ad.last_next_page_info = str(next_off) if next_off < len(all_products) else None
            return batch

        ad.read = AsyncMock(side_effect=read)
        return ad

    with patch("apps.worker.tasks.connectors.build_connector", side_effect=lambda *a, **k: make_adapter()), \
         patch("apps.worker.tasks.connectors.import_connector_entities_task.delay") as mock_delay:
        r1 = await import_connector_entities_task.run(str(org_id), str(conn_id), ["products"])
        assert r1["status"] == "partial"
        assert r1["imported"] == 1000
        assert mock_delay.called

        # Run second resumed chunk
        r2 = await import_connector_entities_task.run(str(org_id), str(conn_id), ["products"])
        assert r2["status"] == "completed"
        assert r2["imported"] == 250

    async with AsyncSessionLocal() as session:
        await set_tenant_context(session, org_id)
        cnt = (await session.execute(select(func.count(Product.id)).where(Product.organization_id == org_id))).scalar_one()
        assert cnt == 1250


async def test_old_invalid_budget_period_and_bank_candidates_and_rate_limits():
    org_id, _, headers = await _org_user("owner")
    async with AsyncSessionLocal() as session:
        await set_tenant_context(session, org_id)
        bad_b = Budget(organization_id=org_id, account_code="5000", period="BAD_OLD", currency="USD", amount=Decimal("100.00"))
        cust = Customer(organization_id=org_id, name="Beta Co", currency="USD")
        session.add_all([bad_b, cust])
        await session.flush()
        inv = Invoice(
            organization_id=org_id,
            customer_id=cust.id,
            invoice_number="INV-CAND-1",
            issue_date=date(2026, 3, 1),
            due_date=date(2026, 3, 31),
            status=InvoiceStatus.PAID,
            currency="USD",
            total_amount=Decimal("325.00"),
            tax_amount=Decimal("0.00"),
        )
        session.add(inv)
        await session.flush()
        pay = Payment(
            organization_id=org_id,
            invoice_id=inv.id,
            amount=Decimal("325.00"),
            payment_date=date(2026, 3, 5),
            method="bank_transfer",
        )
        line = BankStatementLineRecord(
            organization_id=org_id,
            statement_date=date(2026, 3, 5),
            description="Beta Wire",
            amount=Decimal("325.00"),
            currency="USD",
            reference="B1",
        )
        session.add_all([pay, line])
        await session.commit()
        bad_id, line_id, pay_id = str(bad_b.id), str(line.id), str(pay.id)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # Invalid period row must NOT crash GET /budgets/variance with 422!
        var = await client.get("/api/v1/accounting/budgets/variance", headers=headers)
        assert var.status_code == 200, var.text
        rows = var.json()
        assert len(rows) == 1 and rows[0]["invalid_period"] is True and rows[0]["id"] == bad_id
        assert (await client.delete(f"/api/v1/accounting/budgets/{bad_id}", headers=headers)).status_code == 204

        # Candidate payments picker returns exact matching unmatched payment
        cands = await client.get(f"/api/v1/accounting/bank-statements/{line_id}/candidates", headers=headers)
        assert cands.status_code == 200, cands.text
        data = cands.json()
        assert len(data) == 1
        assert data[0]["payment_id"] == pay_id
        assert data[0]["customer_name"] == "Beta Co"
        assert data[0]["invoice_number"] == "INV-CAND-1"

    from packages.config.settings import Settings
    assert Settings.model_fields["rate_limit_requests"].default >= 300
    assert ENDPOINT_LIMITS["/api/v1/auth/login"] == (20, 15 * 60)
