"""Tests for review Item 1: chat and workflow AI steps never hang on org row locks (<5s each)."""

import time
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from apps.api.main import app
from packages.agents.workflow_runner import _run_agent_step
from packages.config.settings import settings
from packages.database.models import Workflow
from packages.database.tenant_context import set_tenant_context
from packages.tools.erp_tools import AgentToolLayer
from tests.conftest import ASYNC_TEST_DB_URL, member_token


def _reply(text: str):
    msg = SimpleNamespace(content=text, tool_calls=None)
    usage = SimpleNamespace(prompt_tokens=10, completion_tokens=5, total_tokens=15)
    return SimpleNamespace(choices=[SimpleNamespace(message=msg)], usage=usage)


@pytest.mark.asyncio
async def test_chat_and_workflow_ai_step_finish_under_5s_without_lock_hang():
    org_id = uuid4()
    user_id = uuid4()
    tok = await member_token(user_id, org_id, "manager")
    headers = {"Authorization": f"Bearer {tok}"}

    async def fake_completion(**kwargs):
        return _reply("Stubbed response")

    with patch.object(settings, "openai_api_key", "sk-test"), \
         patch("litellm.acompletion", side_effect=fake_completion):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            for label, text in [
                ("hello", "hello"),
                ("data", "How many products do we have?"),
                ("doc", "What is our refund policy?"),
            ]:
                t0 = time.perf_counter()
                r = await client.post(
                    "/api/v1/chat",
                    headers=headers,
                    json={"messages": [{"role": "user", "content": text}], "session_id": f"s-{label}"},
                )
                elapsed = time.perf_counter() - t0
                assert r.status_code == 200, f"{label} failed: {r.text}"
                assert elapsed < 5.0, f"{label} took {elapsed:.2f}s (must be < 5s)"

        # Workflow AI step must also finish in < 5s without self-deadlocking
        engine = create_async_engine(ASYNC_TEST_DB_URL, echo=False)
        sf = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
        try:
            async with sf() as session:
                await set_tenant_context(session, org_id)
                wf = Workflow(
                    organization_id=org_id,
                    name="Test WF",
                    slug=f"wf-{uuid4().hex[:6]}",
                    category="general",
                    steps=[],
                )
                tools = AgentToolLayer(org_id, user_id=user_id)
                t0 = time.perf_counter()
                res = await _run_agent_step(wf, {"prompt": "Summarize status"}, tools, session, {})
                elapsed = time.perf_counter() - t0
                assert res["output"] == "Stubbed response"
                assert elapsed < 5.0, f"workflow AI step took {elapsed:.2f}s (must be < 5s)"
        finally:
            await engine.dispose()
