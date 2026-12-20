"""Tests for review Item 2: atomic token reservation stops 8 parallel 9,000-token runs on 10,000 limit."""

import asyncio
from datetime import datetime, timedelta, timezone
from unittest.mock import patch
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from apps.api.main import app
from packages.billing.plan_limits import PlanLimitEnforcer, PlanLimitExceededError
from packages.billing.usage import LLMUsage, finalize_reservation, tokens_used_today
from packages.database.models.erp.agent_runs import AgentRun
from packages.database.tenant_context import set_tenant_context
from tests.conftest import ASYNC_TEST_DB_URL, member_token


def _sf():
    engine = create_async_engine(ASYNC_TEST_DB_URL, echo=False)
    return engine, async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


@pytest.mark.asyncio
async def test_8_parallel_9000_token_reservations_only_1_succeeds_on_10000_limit():
    org_id = uuid4()
    user_id = uuid4()
    await member_token(user_id, org_id, "manager")
    engine, sf = _sf()
    try:
        async def _try_reserve():
            async with sf() as session:
                await set_tenant_context(session, org_id)
                try:
                    return await PlanLimitEnforcer.reserve_tokens(
                        session, org_id, tokens_requested=9000, user_id=user_id, graph_name="parallel"
                    )
                except PlanLimitExceededError:
                    return None

        results = await asyncio.gather(*(_try_reserve() for _ in range(8)))
        succeeded = [r for r in results if r is not None]
        assert len(succeeded) == 1, f"Expected exactly 1 reservation to succeed, got {len(succeeded)}"

        # Finalize with real usage (1,200 tokens) -> remaining unused estimate is freed!
        usage = LLMUsage()
        usage.add(1000, 200, 0.01)
        await finalize_reservation(org_id, succeeded[0], usage, status="completed")

        async with sf() as session:
            await set_tenant_context(session, org_id)
            assert await tokens_used_today(session, org_id) == 1200

            # Abandoned reservation older than TTL (15 min ago) does NOT count
            stale_ts = (datetime.now(timezone.utc) - timedelta(minutes=15)).replace(tzinfo=None)
            session.add(
                AgentRun(
                    organization_id=org_id,
                    user_id=user_id,
                    graph_name="abandoned",
                    prompt="[stale]",
                    status="reserved",
                    token_input=8000,
                    token_output=0,
                    cost_usd=0.0,
                    latency_ms=0,
                    created_at=stale_ts,
                )
            )
            await session.commit()
            assert await tokens_used_today(session, org_id) == 1200
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_tts_usage_is_counted_against_daily_token_budget():
    org_id = uuid4()
    user_id = uuid4()
    tok = await member_token(user_id, org_id, "viewer")

    async def _fake_stream(**kwargs):
        yield b"ID3"

    with patch("apps.api.v1.routes.tts.tts_service.stream_speech", side_effect=_fake_stream):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            r = await client.post(
                "/api/v1/tts/speak",
                headers={"Authorization": f"Bearer {tok}"},
                json={"text": "A" * 400},
            )
            assert r.status_code == 200, r.text

    engine, sf = _sf()
    try:
        async with sf() as session:
            await set_tenant_context(session, org_id)
            used = await tokens_used_today(session, org_id)
            assert used >= 100, f"Expected TTS usage >= 100 tokens recorded, got {used}"
    finally:
        await engine.dispose()
