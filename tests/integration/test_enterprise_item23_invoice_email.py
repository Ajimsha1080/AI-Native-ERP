"""Tests for Item 23: invoice email sent via Celery with retries and duplicate-send protection."""

from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from apps.worker.tasks.notifications import send_invoice_email_task
from packages.database.models import Organization
from packages.database.tenant_context import set_tenant_context
from packages.erp.repositories.sales_repo import SalesRepository
from tests.conftest import ASYNC_TEST_DB_URL


def _sf():
    engine = create_async_engine(ASYNC_TEST_DB_URL, echo=False)
    return engine, async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


@pytest.mark.asyncio
async def test_send_invoice_email_task_deduplicates():
    org_id = uuid4()
    engine, sf = _sf()
    try:
        async with sf() as session:
            await set_tenant_context(session, org_id)
            session.add(Organization(id=org_id, name="Email Inv", slug=f"einv-{org_id.hex[:8]}"))
            await session.flush()
            repo = SalesRepository(session)
            cust = await repo.create_customer(org_id, name="Acme", email="billing@acme.example")
            inv = await repo.create_invoice(
                organization_id=org_id,
                invoice_number=f"INV-MAIL-{uuid4().hex[:6]}",
                issue_date=date.today(),
                due_date=date.today() + timedelta(days=30),
                customer_id=cust.id,
                lines=[{"description": "Svc", "quantity": 1, "unit_price": Decimal("100.00")}],
            )
            inv = await repo.issue_invoice(org_id, inv.id)
            await session.commit()
            inv_id = inv.id
    finally:
        await engine.dispose()

    mock_smtp = MagicMock(return_value=True)
    with patch("apps.worker.tasks.notifications._dispatch_smtp_sync", mock_smtp):
        r1 = await send_invoice_email_task.run(str(org_id), str(inv_id))
        r2 = await send_invoice_email_task.run(str(org_id), str(inv_id))

    assert r1["status"] == "sent"
    assert r2["status"] == "duplicate_skipped"
    assert mock_smtp.call_count == 1
