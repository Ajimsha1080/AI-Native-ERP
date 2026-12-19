"""Tests for Item 16: paginated knowledge documents and sanitized SSE Command Center streaming."""

from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from apps.api.main import app
from packages.database.models import Document
from packages.database.tenant_context import set_tenant_context
from tests.conftest import ASYNC_TEST_DB_URL, member_token


def _sf():
    engine = create_async_engine(ASYNC_TEST_DB_URL, echo=False)
    return engine, async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


@pytest.mark.asyncio
async def test_knowledge_documents_pagination():
    org_id = uuid4()
    tok = await member_token(uuid4(), org_id, "manager")
    engine, sf = _sf()
    try:
        async with sf() as session:
            await set_tenant_context(session, org_id)
            for i in range(5):
                session.add(
                    Document(
                        organization_id=org_id,
                        name=f"Doc {i}",
                        slug=f"doc-{i}-{uuid4().hex[:6]}",
                        file_name=f"doc_{i}.txt",
                        access_level="global",
                    )
                )
            await session.commit()

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            r1 = await client.get(
                "/api/v1/knowledge/documents?page=1&page_size=2",
                headers={"Authorization": f"Bearer {tok}"},
            )
            assert r1.status_code == 200
            assert r1.headers["X-Total-Count"] == "5"
            assert len(r1.json()) == 2

            r3 = await client.get(
                "/api/v1/knowledge/documents?page=3&page_size=2",
                headers={"Authorization": f"Bearer {tok}"},
            )
            assert r3.status_code == 200
            assert len(r3.json()) == 1
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_command_stream_sanitizes_output_before_sending():
    org_id = uuid4()
    tok = await member_token(uuid4(), org_id, "manager")
    secret_key = "sk_" + "live_" + "1234567890abcdef1234567890"
    dirty = f"Result ready. <script>alert(1)</script> Key: {secret_key}"

    with patch("packages.ai.litellm_gateway.llm_configured", return_value=True), \
         patch("packages.agents.graph.graph.check_token_budget", new=AsyncMock()), \
         patch(
             "packages.agents.graph.graph.run_erp_agent",
             new=AsyncMock(return_value={"response": dirty, "routed_to": "finance_agent"}),
         ):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            r = await client.get(
                "/api/v1/dashboard/command/stream?query=status",
                headers={"Authorization": f"Bearer {tok}"},
            )
            assert r.status_code == 200
            body = r.text
            assert secret_key not in body
            assert "<script>" not in body
            assert "BLOCKED_SCRIPT_TAG" in body
            assert "API_KEY_REDACTED" in body
