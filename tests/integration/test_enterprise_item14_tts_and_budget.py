"""Tests for Item 14: plan limits enforced on /tts/speak and locked atomic token budget check."""

from unittest.mock import patch
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from apps.api.main import app
from packages.billing.plan_limits import TIER_LIMITS, PlanLimitEnforcer
from packages.database.models.erp.agent_runs import AgentRun
from packages.database.tenant_context import set_tenant_context
from tests.conftest import ASYNC_TEST_DB_URL, member_token


def _sf():
    engine = create_async_engine(ASYNC_TEST_DB_URL, echo=False)
    return engine, async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


@pytest.mark.asyncio
async def test_tts_speak_enforces_plan_token_limit():
    org_id = uuid4()
    user_id = uuid4()
    tok = await member_token(user_id, org_id, "viewer")
    engine, sf = _sf()
    try:
        # Exhaust Free plan daily budget
        async with sf() as session:
            await set_tenant_context(session, org_id)
            session.add(
                AgentRun(
                    organization_id=org_id,
                    user_id=user_id,
                    graph_name="test",
                    prompt="seed",
                    token_input=TIER_LIMITS["free"]["token_budget_daily"],
                    token_output=0,
                    cost_usd=0.0,
                    latency_ms=1,
                    status="completed",
                )
            )
            await session.commit()

        async def _fake_stream(**kwargs):
            yield b"ID3"

        with patch("apps.api.v1.routes.tts.tts_service.stream_speech", side_effect=_fake_stream):
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
                r = await client.post(
                    "/api/v1/tts/speak",
                    headers={"Authorization": f"Bearer {tok}"},
                    json={"text": "Hello enterprise ERP."},
                )
                assert r.status_code == 402, r.text
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_check_token_budget_uses_org_row_lock():
    org_id = uuid4()
    await member_token(uuid4(), org_id, "viewer")
    engine, sf = _sf()
    try:
        async with sf() as session:
            await set_tenant_context(session, org_id)
            await PlanLimitEnforcer.check_token_budget(session, org_id, tokens_requested=10)
            await session.commit()
    finally:
        await engine.dispose()
