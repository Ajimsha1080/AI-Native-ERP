"""
Phase 7 Integration Tests: Billing Hardening and Worker Health Diagnostics.

Verifies:
1. Removal of mock billing fallback URLs (including `?portal=mock`) in non-test environments;
   behaving identically across dev, staging, and production when keys are missing (503 Service Unavailable).
2. Health check task: real DB check with failure path verification.
3. Health check task: real Redis and Celery queue depth checks with failure path verification.
4. Health check task: real LLM provider probe with failure path verification.
5. Health check task: real Stripe probe with failure path verification.
"""

import uuid
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from fastapi import HTTPException

from packages.config.settings import settings
from packages.billing.stripe_client import StripeBillingClient
from apps.worker.tasks import health


@pytest.mark.asyncio
async def test_billing_checkout_fails_fast_outside_test_environment_without_key():
    """Verifies that checkout refuses mock session creation outside testing and raises 503."""
    org_id = uuid.uuid4()

    # In production/staging/dev without stripe_secret_key: must fail clearly with 503
    for env in ("production", "staging", "development"):
        with patch.object(settings, "environment", env):
            with patch.object(settings, "stripe_secret_key", ""):
                with pytest.raises(HTTPException) as exc_info:
                    await StripeBillingClient.create_checkout_session(
                        organization_id=org_id,
                        plan="pro",
                        success_url="http://localhost:3000/billing/success",
                        cancel_url="http://localhost:3000/billing/cancel",
                    )
                assert exc_info.value.status_code == 503
                assert "STRIPE_SECRET_KEY is required" in exc_info.value.detail


@pytest.mark.asyncio
async def test_billing_portal_fails_fast_outside_test_environment_without_key():
    """Verifies that portal refuses mock URL (?portal=mock) outside testing and raises 503."""
    org_id = uuid.uuid4()

    for env in ("production", "staging", "development"):
        with patch.object(settings, "environment", env):
            with patch.object(settings, "stripe_secret_key", ""):
                with pytest.raises(HTTPException) as exc_info:
                    await StripeBillingClient.create_portal_session(
                        organization_id=org_id,
                        return_url="http://localhost:3000/billing",
                    )
                assert exc_info.value.status_code == 503
                assert "STRIPE_SECRET_KEY is required" in exc_info.value.detail


@pytest.mark.asyncio
async def test_health_reports_every_check_when_the_database_is_down():
    """One failing check is reported as critical and does not stop the others."""
    with patch.object(health, "AsyncSessionLocal", side_effect=ConnectionRefusedError("refused")), patch.object(
        health, "_check_redis", return_value={"status": "healthy", "queue_depth": 3}
    ):
        result = await health.check_system_health_task()
    assert result["status"] == "unhealthy"
    assert result["checks"]["database"] == {"status": "critical", "error": "ConnectionRefusedError"}
    assert result["checks"]["redis"]["queue_depth"] == 3
    assert "resources" in result["checks"]


@pytest.mark.parametrize("depth, expected", [(42, "healthy"), (5000, "warning")])
def test_health_reads_the_queue_depth(depth, expected):
    client = MagicMock()
    client.llen.return_value = depth
    with patch("redis.from_url", return_value=client):
        result = health._check_redis()
    assert (result["status"], result["queue_depth"]) == (expected, depth)


@pytest.mark.asyncio
async def test_health_reports_unreachable_redis():
    client = MagicMock()
    client.ping.side_effect = ConnectionError("unreachable")
    with patch("redis.from_url", return_value=client):
        result = await health.check_system_health_task()
    assert result["checks"]["redis"]["status"] == "critical"
    assert result["status"] == "unhealthy"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "setting, name", [("openai_api_key", "openai"), ("anthropic_api_key", "anthropic"), ("stripe_secret_key", "stripe")]
)
async def test_health_reports_a_refused_provider_key(setting, name):
    with patch.object(health.settings, setting, "test-key"), patch.object(
        httpx.AsyncClient, "get", new=AsyncMock(return_value=httpx.Response(401))
    ):
        result = await health.check_system_health_task()
    assert result["checks"][name] == {"status": "warning", "error": "HTTP 401"}


def test_health_skips_providers_that_are_not_configured():
    assert health._provider_requests() == {}
