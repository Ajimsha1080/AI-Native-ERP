"""Phase 2 backend regression tests: dashboard metrics, legacy invoice ledger posting, worker department access."""

from datetime import date
from decimal import Decimal
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from apps.api.main import app
from apps.worker.tasks.agent_runs import run_agent_async
from apps.worker.tasks.agents import execute_agent_task
from packages.database.core import async_session_scope
from packages.database.models import Agent, AgentType, User
from packages.database.models.erp.accounting import JournalEntry
from packages.database.models.erp.sales import Customer, Invoice, InvoiceLine, InvoiceStatus, Payment
from packages.database.tenant_context import set_tenant_context
from packages.erp.repositories.sales_repo import SalesRepository
from packages.rag.access import ALL_DEPARTMENTS, readable_departments
from tests.conftest import member_token


@pytest.mark.asyncio
async def test_dashboard_metrics_exclude_tax_and_invented_fields():
    org_id = uuid4()
    user_id = uuid4()
    token = await member_token(user_id=user_id, org_id=org_id, role="admin")

    async with async_session_scope() as session:
        await set_tenant_context(session, org_id)
        cust = Customer(organization_id=org_id, name="Acme", currency="USD")
        session.add(cust)
        await session.flush()
        inv = Invoice(
            organization_id=org_id,
            customer_id=cust.id,
            invoice_number="INV-P2-001",
            issue_date=date(2026, 1, 10),
            due_date=date(2026, 2, 10),
            status=InvoiceStatus.PAID,
            total_amount=Decimal("1100.00"),
            tax_amount=Decimal("100.00"),
            currency="USD",
        )
        session.add(inv)
        await session.commit()

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        headers = {"Authorization": f"Bearer {token}"}

        home = await client.get("/api/v1/dashboard/home", headers=headers)
        assert home.status_code == 200
        assert home.json()["total_revenue"] == "$1,000.00"

        fin = await client.get("/api/v1/dashboard/finance", headers=headers)
        assert fin.status_code == 200
        fin_data = fin.json()
        assert fin_data["kpis"][0]["value"] == "$1,000.00"
        assert "Sentinel" not in fin_data["insight"]["title"]

        sales = await client.get("/api/v1/dashboard/sales", headers=headers)
        assert sales.status_code == 200
        for opp in sales.json().get("opportunities", []):
            assert "probability" not in opp

        ops = await client.get("/api/v1/dashboard/operations", headers=headers)
        assert ops.status_code == 200
        ops_data = ops.json()
        assert "activeShipments" not in ops_data
        assert "delayedShipments" not in ops_data


@pytest.mark.asyncio
async def test_legacy_sent_invoice_posts_invoice_and_earlier_payments_on_new_payment():
    org_id = uuid4()
    user_id = uuid4()
    await member_token(user_id=user_id, org_id=org_id, role="manager")

    async with async_session_scope() as session:
        await set_tenant_context(session, org_id)
        cust = Customer(organization_id=org_id, name="Legacy Corp", currency="USD")
        session.add(cust)
        await session.flush()

        # Simulate a legacy SENT invoice and an earlier unposted partial payment
        inv = Invoice(
            organization_id=org_id,
            customer_id=cust.id,
            invoice_number="INV-LEG-1",
            issue_date=date(2025, 11, 1),
            due_date=date(2025, 12, 1),
            status=InvoiceStatus.SENT,
            total_amount=Decimal("550.00"),
            tax_amount=Decimal("50.00"),
            currency="USD",
        )
        session.add(inv)
        await session.flush()
        session.add(
            InvoiceLine(
                organization_id=org_id,
                invoice_id=inv.id,
                description="Service",
                quantity=Decimal("1"),
                unit_price=Decimal("500.00"),
                line_total=Decimal("500.00"),
                tax_rate=Decimal("10.00"),
            )
        )
        earlier = Payment(
            organization_id=org_id,
            invoice_id=inv.id,
            amount=Decimal("200.00"),
            payment_date=date(2025, 11, 15),
            method="bank_transfer",
        )
        session.add(earlier)
        await session.commit()
        inv_id = inv.id
        earlier_id = earlier.id

    new_payment_date = date(2026, 2, 1)
    async with async_session_scope() as session:
        await set_tenant_context(session, org_id)
        repo = SalesRepository(session)
        new_payment = await repo.record_payment(
            organization_id=org_id,
            invoice_id=inv_id,
            amount=Decimal("350.00"),
            payment_date=new_payment_date,
            method="wire",
            recorded_by_id=user_id,
        )
        await session.commit()
        new_pay_id = new_payment.id

    async with async_session_scope() as session:
        await set_tenant_context(session, org_id)
        inv_entry = (
            await session.execute(
                select(JournalEntry).where(
                    JournalEntry.organization_id == org_id,
                    JournalEntry.reference == f"invoice:{inv_id}",
                )
            )
        ).scalar_one()
        earlier_entry = (
            await session.execute(
                select(JournalEntry).where(
                    JournalEntry.organization_id == org_id,
                    JournalEntry.reference == f"payment:{earlier_id}",
                )
            )
        ).scalar_one()
        new_entry = (
            await session.execute(
                select(JournalEntry).where(
                    JournalEntry.organization_id == org_id,
                    JournalEntry.reference == f"payment:{new_pay_id}",
                )
            )
        ).scalar_one()

        assert inv_entry.entry_date == new_payment_date
        assert earlier_entry.entry_date == new_payment_date
        assert new_entry.entry_date == new_payment_date


@pytest.mark.asyncio
async def test_worker_agent_runs_use_user_department_access():
    org_id = uuid4()
    user_id = uuid4()
    await member_token(user_id=user_id, org_id=org_id, role="manager")

    async with async_session_scope() as session:
        await set_tenant_context(session, org_id)
        user = (await session.execute(select(User).where(User.id == user_id))).scalar_one()
        user.department = "finance"
        agent = Agent(
            organization_id=org_id,
            name="Worker Test Agent",
            slug=f"worker-test-{uuid4().hex[:8]}",
            type=AgentType.FINANCE,
            status="active",
        )
        session.add(agent)
        await session.commit()
        agent_id = agent.id

    expected_depts = readable_departments("manager", "finance")
    assert expected_depts != ALL_DEPARTMENTS
    assert "finance" in expected_depts

    fake_result = {
        "response": "ok",
        "tokens_used": 10,
        "cost_usd": 0.0,
        "routed_to": "ERP Assistant",
    }

    with patch("apps.worker.tasks.agents.run_erp_agent", new=AsyncMock(return_value=fake_result)) as mock_exec:
        await execute_agent_task(
            str(org_id),
            str(agent_id),
            str(user_id),
            "manager",
            {"prompt": "Check budget"},
        )
        assert mock_exec.await_args.kwargs["readable_departments"] == expected_depts

    with patch("apps.worker.tasks.agent_runs.run_erp_agent", new=AsyncMock(return_value=fake_result)) as mock_async:
        await run_agent_async(
            str(org_id),
            str(user_id),
            "manager",
            "Check budget",
        )
        assert mock_async.await_args.kwargs["readable_departments"] == expected_depts
