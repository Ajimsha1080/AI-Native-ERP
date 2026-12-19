"""Tests for Item 3: Stripe webhook ordering, current sub guard, price_id plan, customer reuse, in-place upgrade, Free allowance on cancel."""

import json
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from packages.billing.plan_limits import PlanLimitEnforcer
from packages.billing.stripe_client import StripeBillingClient
from packages.config.settings import settings
from packages.database.models.organization import Organization
from tests.conftest import ASYNC_TEST_DB_URL


def _sf():
    engine = create_async_engine(ASYNC_TEST_DB_URL, echo=False)
    return engine, async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


def _signed_payload(event: dict):
    return json.dumps(event).encode("utf-8"), "sig_mock"


@pytest.mark.asyncio
async def test_cancelled_org_gets_free_plan_ai_allowance():
    org_id = uuid4()
    engine, sf = _sf()
    try:
        async with sf() as session:
            session.add(
                Organization(
                    id=org_id,
                    name="Cancelled Org",
                    slug=f"canc-{org_id.hex[:8]}",
                    plan="free",
                    settings={"subscription_status": "canceled"},
                )
            )
            await session.commit()

        async with sf() as session:
            details = await PlanLimitEnforcer.get_org_plan_details(session, org_id)
            assert details["plan"] == "free"
            assert details["is_gated"] is False
            # Should NOT raise 402
            await PlanLimitEnforcer.check_token_budget(session, org_id, tokens_requested=100)
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_webhook_ignores_non_current_sub_and_out_of_order_and_uses_price_id():
    org_id = uuid4()
    engine, sf = _sf()
    try:
        async with sf() as session:
            session.add(
                Organization(
                    id=org_id,
                    name="Stripe Ord",
                    slug=f"sord-{org_id.hex[:8]}",
                    plan="pro",
                    settings={
                        "stripe_customer_id": f"cus_{org_id.hex[:8]}",
                        "stripe_subscription_id": "sub_current",
                        "subscription_status": "active",
                        "last_stripe_event_created": 2000,
                    },
                )
            )
            await session.commit()

        with patch.object(settings, "stripe_webhook_secret", ""), \
             patch.object(settings, "stripe_price_id_pro", "price_pro_123"), \
             patch.object(settings, "stripe_price_id_enterprise", "price_ent_456"):
            # 1) Event for a DIFFERENT (old) subscription must be ignored
            old_sub_event = {
                "id": f"evt_oldsub_{uuid4().hex[:8]}",
                "type": "customer.subscription.deleted",
                "created": 3000,
                "data": {
                    "object": {
                        "id": "sub_old",
                        "customer": f"cus_{org_id.hex[:8]}",
                        "metadata": {"organization_id": str(org_id)},
                    }
                },
            }
            p, s = _signed_payload(old_sub_event)
            res1 = await StripeBillingClient.handle_webhook(p, s)
            assert res1["status"] == "ignored_other_subscription"

            # 2) Out-of-order (older created=1500 < 2000) event must be ignored
            stale_event = {
                "id": f"evt_stale_{uuid4().hex[:8]}",
                "type": "customer.subscription.updated",
                "created": 1500,
                "data": {
                    "object": {
                        "id": "sub_current",
                        "customer": f"cus_{org_id.hex[:8]}",
                        "status": "canceled",
                        "metadata": {"organization_id": str(org_id)},
                    }
                },
            }
            p, s = _signed_payload(stale_event)
            res2 = await StripeBillingClient.handle_webhook(p, s)
            assert res2["status"] == "ignored_out_of_order"

            # 3) Newer event updates plan from price_id even when metadata.plan disagrees
            upgrade_event = {
                "id": f"evt_upg_{uuid4().hex[:8]}",
                "type": "customer.subscription.updated",
                "created": 4000,
                "data": {
                    "object": {
                        "id": "sub_current",
                        "customer": f"cus_{org_id.hex[:8]}",
                        "status": "active",
                        "metadata": {"organization_id": str(org_id), "plan": "pro"},
                        "items": {"data": [{"price": {"id": "price_ent_456"}}]},
                    }
                },
            }
            p, s = _signed_payload(upgrade_event)
            res3 = await StripeBillingClient.handle_webhook(p, s)
            assert res3["status"] == "processed"

        async with sf() as session:
            org = await session.get(Organization, org_id)
            assert org.plan == "enterprise"
            assert org.settings["subscription_status"] == "active"
            assert org.settings["last_stripe_event_created"] == 4000
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_checkout_reuses_customer_and_modifies_active_subscription():
    org_id = uuid4()
    engine, sf = _sf()
    try:
        async with sf() as session:
            session.add(
                Organization(
                    id=org_id,
                    name="Stripe Sub",
                    slug=f"ssub-{org_id.hex[:8]}",
                    plan="pro",
                    settings={
                        "stripe_customer_id": "cus_existing",
                        "stripe_subscription_id": "sub_active_1",
                        "subscription_status": "active",
                    },
                )
            )
            await session.commit()

        mock_sub = MagicMock()
        mock_sub.id = "sub_active_1"
        mock_sub.__getitem__ = lambda self, k: {"data": [{"id": "si_item_1"}]} if k == "items" else "active"
        mock_sub.get = lambda k, d=None: {"data": [{"id": "si_item_1"}]} if k == "items" else ("active" if k == "status" else d)

        mock_modify = MagicMock(return_value=mock_sub)
        mock_create = MagicMock()
        with patch.object(settings, "stripe_secret_key", "sk_test_fake"), \
             patch.object(settings, "stripe_price_id_enterprise", "price_ent_456"), \
             patch("stripe.Subscription.retrieve", return_value=mock_sub), \
             patch("stripe.Subscription.modify", mock_modify), \
             patch("stripe.checkout.Session.create", mock_create):
            res = await StripeBillingClient.create_checkout_session(org_id, "enterprise")
            assert res["updated_in_place"] is True
            mock_create.assert_not_called()
            mock_modify.assert_called_once()
    finally:
        await engine.dispose()
