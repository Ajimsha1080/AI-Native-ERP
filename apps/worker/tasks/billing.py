"""Billing retry & alerting tasks."""

import logging
from uuid import UUID

from apps.worker.runtime import async_task
from packages.billing.stripe_client import StripeBillingClient

logger = logging.getLogger("worker.billing")


@async_task(bind=True, name="billing.retry_cancel_subscription", max_retries=5)
async def retry_cancel_subscription_task(self, organization_id: str) -> dict:
    """Retry Stripe subscription cancellation after a workspace is closed, alerting on failure."""
    org_uuid = UUID(organization_id)
    try:
        return await StripeBillingClient.cancel_subscription(org_uuid)
    except Exception as exc:
        logger.error("Stripe cancellation retry failed for organization %s: %s", organization_id, exc)
        try:
            import sentry_sdk
            sentry_sdk.capture_exception(exc)
        except Exception:
            pass
        if self is not None and getattr(self, "request", None) is not None:
            countdown = 60 * (2 ** self.request.retries)
            raise self.retry(exc=exc, countdown=countdown)
        raise
