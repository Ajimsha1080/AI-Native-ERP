"""Phase 9 billing error-handling & cancellation retry tests."""

from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest
import stripe
from fastapi import HTTPException
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from apps.api.main import app
from packages.billing.stripe_client import StripeBillingClient
from packages.database.core import async_session_scope
from packages.database.models import AuditEvent, Organization
from packages.database.tenant_context import set_tenant_context
from tests.conftest import member_token


@pytest.mark.asyncio
async def test_cancel_subscription_errors_without_key_or_subscription():
    org_id = uuid4()
    await member_token(user_id=uuid4(), org_id=org_id, role="owner")

    with patch("packages.billing.stripe_client.settings") as mock_settings:
        mock_settings.stripe_secret_key = ""
        with pytest.raises(HTTPException) as exc1:
            await StripeBillingClient.cancel_subscription(org_id)
        assert exc1.value.status_code == 503

        mock_settings.stripe_secret_key = "sk_test_123"
        with pytest.raises(HTTPException) as exc2:
            await StripeBillingClient.cancel_subscription(org_id)
        assert exc2.value.status_code == 400


@pytest.mark.asyncio
async def test_get_invoices_raises_on_stripe_failure():
    org_id = uuid4()
    await member_token(user_id=uuid4(), org_id=org_id, role="owner")

    async with async_session_scope() as session:
        org = (await session.execute(select(Organization).where(Organization.id == org_id))).scalar_one()
        org.settings = {"stripe_customer_id": "cus_123"}
        await session.commit()

    with patch("packages.billing.stripe_client.settings") as mock_settings, patch(
        "packages.billing.stripe_client.stripe.Invoice.list",
        side_effect=stripe.error.APIConnectionError("network down"),
    ):
        mock_settings.stripe_secret_key = "sk_test_123"
        with pytest.raises(HTTPException) as exc:
            await StripeBillingClient.get_invoices(org_id)
        assert exc.value.status_code == 502


@pytest.mark.asyncio
async def test_close_workspace_enqueues_retry_and_audits_when_stripe_fails():
    org_id = uuid4()
    owner_id = uuid4()
    token = await member_token(user_id=owner_id, org_id=org_id, role="owner")

    async with async_session_scope() as session:
        org = (await session.execute(select(Organization).where(Organization.id == org_id))).scalar_one()
        org.settings = {"stripe_subscription_id": "sub_123"}
        await session.commit()

    mock_delay = MagicMock()
    transport = ASGITransport(app=app)
    with patch(
        "apps.api.v1.routes.compliance.StripeBillingClient.cancel_subscription",
        side_effect=stripe.error.APIConnectionError("stripe down"),
    ), patch("apps.worker.tasks.billing.retry_cancel_subscription_task.delay", new=mock_delay):
        async with AsyncClient(transport=transport, base_url="http://testserver") as client:
            res = await client.post(
                "/api/v1/compliance/delete-account?confirm_text=DELETE-MY-DATA",
                headers={"Authorization": f"Bearer {token}"},
            )
            assert res.status_code == 200
            assert res.json()["status"] == "scheduled"

    mock_delay.assert_called_once_with(str(org_id))
    async with async_session_scope() as session:
        await set_tenant_context(session, org_id)
        events = (
            await session.execute(select(AuditEvent).where(AuditEvent.organization_id == org_id))
        ).scalars().all()
        assert any(e.event_name == "Stripe Cancellation Failed" for e in events)
