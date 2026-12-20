"""Regression tests for the defects found in the release-readiness audit."""

import asyncio
import hashlib
import hmac
import json
import subprocess
import sys
from datetime import timedelta
from unittest.mock import patch
from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import create_async_engine

from apps.api.main import app
from apps.worker.tasks.workflows import _is_due, run_due_workflows_task
from packages.billing.plan_limits import PlanLimitEnforcer, PlanLimitExceededError
from packages.billing.usage import LLMUsage, record_agent_run, tokens_used_today
from packages.database.core import AsyncSessionLocal
from packages.database.models import Connector, ConnectorConfig, KnowledgeChunk, Workflow
from packages.database.models.base import utc_now
from packages.database.tenant_context import set_tenant_context
from packages.rag.tenant_index import TenantIndex
from packages.security.encryption import DecryptionError
from packages.security.outbound import OutboundUrlError, public_http_client
from tests.conftest import ASYNC_TEST_DB_URL, member_token


@pytest.fixture
async def client():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
        yield http


async def new_member(role="owner", org_id=None):
    org_id, user_id = org_id or uuid4(), uuid4()
    token = await member_token(user_id, org_id, role)
    return org_id, user_id, {"Authorization": f"Bearer {token}"}


# ── Tenancy ──────────────────────────────────────────────────


async def test_child_tables_hide_rows_of_other_tenants(client):
    """knowledge_chunks has no tenant column and used to be readable by every tenant."""
    from apps.worker.tasks.knowledge import process_document_task
    from packages.config.settings import settings

    org_a, _, headers = await new_member()
    org_b, _, _ = await new_member()
    with patch("apps.worker.tasks.knowledge.process_document_task.delay") as mock_delay:
        response = await client.post(
            "/api/v1/knowledge/upload", headers=headers, files={"file": ("a.txt", b"The vault code is tangerine.", "text/plain")}
        )
    # Upload is now async via Celery (returns 202 pending)
    assert response.status_code == 202, response.text
    kwargs = mock_delay.call_args.kwargs
    with patch("apps.worker.tasks.knowledge.embedding_service.embed_documents", return_value=[[0.1] * settings.embedding_dimension]):
        res = await process_document_task.run(**kwargs)
    assert res["status"] == "indexed"
    for org_id, expected in ((org_a, True), (org_b, False)):
        async with AsyncSessionLocal() as session:
            await set_tenant_context(session, org_id)
            count = (await session.execute(select(func.count(KnowledgeChunk.id)))).scalar()
            assert bool(count) is expected


async def test_token_role_is_not_trusted(client):
    """The database decides the role; a token may be older than a demotion."""
    org_id, user_id, _ = await new_member("viewer")
    from packages.auth.tokens import create_access_token

    forged = create_access_token(user_id=user_id, org_id=org_id, role="owner")
    response = await client.post(
        "/api/v1/inventory/products",
        headers={"Authorization": f"Bearer {forged}"},
        json={"sku": "A", "name": "A", "unit_price": 1, "cost_price": 1},
    )
    assert response.status_code == 403


# ── Knowledge ────────────────────────────────────────────────


async def test_uploaded_documents_survive_a_restart_and_can_be_deleted(client):
    from apps.worker.tasks.knowledge import process_document_task
    from packages.config.settings import settings

    org_id, _, headers = await new_member()
    content = b"Refunds above 500 dollars need approval from the finance director."
    with patch("apps.worker.tasks.knowledge.process_document_task.delay") as mock_delay:
        uploaded = await client.post("/api/v1/knowledge/upload", headers=headers, files={"file": ("refunds.txt", content)})
        assert uploaded.status_code == 202, uploaded.text
        # The same title twice must not collide
        again = await client.post("/api/v1/knowledge/upload", headers=headers, files={"file": ("refunds.txt", content)})
        assert again.status_code == 202, again.text
    fake_emb = [[0.1] * settings.embedding_dimension]
    with patch("apps.worker.tasks.knowledge.embedding_service.embed_documents", return_value=fake_emb):
        for call in mock_delay.call_args_list:
            res = await process_document_task.run(**call.kwargs)
            assert res["status"] == "indexed"

    async def found() -> int:
        # A new index has nothing in memory, like a restarted or second server process
        async with AsyncSessionLocal() as session:
            await set_tenant_context(session, org_id)
            engine = await TenantIndex().engine_for(session, org_id)
        with patch.object(engine.vector_store.embedder, "embed_documents", return_value=fake_emb):
            dense, sparse = engine.hybrid_retrieve(["refunds approval finance director"], tenant_id=str(org_id))
        assert len(dense) == len(sparse)
        return len(dense)

    assert await found() == 2
    documents = (await client.get("/api/v1/knowledge/documents", headers=headers)).json()
    for document in documents:
        assert (await client.delete(f"/api/v1/knowledge/documents/{document['id']}", headers=headers)).status_code == 204
    assert await found() == 0


async def test_simultaneous_first_uploads_share_one_knowledge_base(client):
    _, _, headers = await new_member()
    with patch("apps.worker.tasks.knowledge.process_document_task.delay"):
        responses = await asyncio.gather(
            *(client.post("/api/v1/knowledge/upload", headers=headers, files={"file": (f"{i}.txt", b"text")}) for i in range(4))
        )
    assert [r.status_code for r in responses] == [202] * 4


async def test_upload_limits(client):
    from packages.config.settings import settings

    _, _, headers = await new_member()
    with patch.object(settings, "max_upload_size", 10):
        big = await client.post("/api/v1/knowledge/upload", headers=headers, files={"file": ("b.txt", b"x" * 11)})
    assert big.status_code == 413
    empty = await client.post("/api/v1/knowledge/upload", headers=headers, files={"file": ("e.txt", b" ")})
    assert empty.status_code == 422
    binary = await client.post("/api/v1/knowledge/upload", headers=headers, files={"file": ("e.docx", b"PK\x03\x04\x00\x00")})
    assert binary.status_code == 415


# ── Outgoing requests ────────────────────────────────────────


@pytest.mark.parametrize(
    "url", ["http://127.0.0.1/", "http://localhost/", "http://169.254.169.254/latest", "http://10.0.0.1/", "http://[::1]/"]
)
async def test_connectors_cannot_reach_private_addresses(url):
    async with public_http_client() as http:
        with pytest.raises(OutboundUrlError):
            await http.get(url)


# ── Webhooks ─────────────────────────────────────────────────


async def test_webhook_needs_the_connectors_own_secret_and_is_stored_once(client):
    org_id, _, _ = await new_member()
    secret, connector_id = "s" * 32, uuid4()
    async with AsyncSessionLocal() as session:
        await set_tenant_context(session, org_id)
        session.add(
            Connector(id=connector_id, organization_id=org_id, name="Shop", slug="shop", type="custom", provider="custom", implementation_type="REST", is_active=True)
        )
        await session.flush()
        session.add(ConnectorConfig(connector_id=connector_id, name="Credentials", config_type="credentials", api_secret=secret))
        await session.commit()

    body = json.dumps({"event": "order.created", "id": 1}).encode()
    url = f"/api/v1/webhooks/{org_id}/{connector_id}"
    good = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    assert (await client.post(url, content=body)).status_code == 401
    assert (await client.post(url, content=body, headers={"X-Webhook-Signature": "0" * 64})).status_code == 401
    first = await client.post(url, content=body, headers={"X-Webhook-Signature": good})
    assert (first.status_code, first.json()["status"]) == (202, "accepted")
    assert (await client.post(url, content=body, headers={"X-Webhook-Signature": good})).json()["status"] == "duplicate"


async def test_connector_secrets_are_encrypted_at_rest():
    org_id, _, _ = await new_member()
    connector_id = uuid4()
    async with AsyncSessionLocal() as session:
        await set_tenant_context(session, org_id)
        session.add(Connector(id=connector_id, organization_id=org_id, name="C", slug="c", type="custom", provider="custom", implementation_type="REST"))
        await session.flush()
        session.add(ConnectorConfig(connector_id=connector_id, name="Credentials", config_type="credentials", api_secret="plain-secret"))
        await session.commit()
    engine = create_async_engine(ASYNC_TEST_DB_URL)
    async with engine.connect() as conn:
        stored = (
            await conn.execute(text("SELECT api_secret FROM connector_configs WHERE connector_id = :id"), {"id": connector_id})
        ).scalar()
    await engine.dispose()
    assert stored and "plain-secret" not in stored
    assert issubclass(DecryptionError, Exception)


# ── Plan limits ──────────────────────────────────────────────


async def test_token_budget_counts_real_usage():
    org_id, user_id, _ = await new_member()
    usage = LLMUsage()
    usage.add(10_000_000, 1)
    await record_agent_run(org_id, user_id, "test", "question", "answer", usage, 5)
    async with AsyncSessionLocal() as session:
        await set_tenant_context(session, org_id)
        assert await tokens_used_today(session, org_id) == 10_000_001
        with pytest.raises(PlanLimitExceededError):
            await PlanLimitEnforcer.check_token_budget(session, org_id)


# ── Workflows ────────────────────────────────────────────────


async def test_scheduled_workflow_is_queued_once_when_due(client):
    org_id, _, headers = await new_member()
    created = await client.post(
        "/api/v1/workflows",
        headers=headers,
        json={"name": "Daily stock", "category": "inventory", "cron": "* * * * *", "steps": [{"name": "s", "tool": "get_inventory"}]},
    )
    assert created.status_code == 201, created.text
    workflow_id = created.json()["id"]
    assert (await client.put(f"/api/v1/workflows/{workflow_id}", headers=headers, json={"status": "active"})).status_code == 200
    async with AsyncSessionLocal() as session:
        await set_tenant_context(session, org_id)
        workflow = await session.get(Workflow, UUID(workflow_id))
        workflow.trigger_config = {**workflow.trigger_config, "scheduled_at": (utc_now() - timedelta(minutes=5)).isoformat()}
        workflow.trigger_config.pop("last_started_at", None)
        await session.commit()
    with patch("apps.worker.tasks.workflows.execute_workflow_task.delay") as delay:
        await run_due_workflows_task()
        mine = [c for c in delay.call_args_list if c.args[1] == workflow_id]
        assert len(mine) == 1
        await run_due_workflows_task()
        assert len([c for c in delay.call_args_list if c.args[1] == workflow_id]) == 1


def test_cron_schedule_not_due_before_its_time():
    now = utc_now()
    assert not _is_due({"cron": f"{(now.minute + 30) % 60} * * * *", "scheduled_at": now.isoformat()})


def test_worker_runs_coroutine_tasks_to_completion():
    """Celery used to call the coroutine function, never await it and report success."""
    code = (
        "from apps.worker.runtime import async_task\n"
        "@async_task(name='t')\n"
        "async def task(value):\n    return value * 2\n"
        "assert task(21) == 42\n"
        "assert task.apply(args=(21,)).get() == 42\n"
    )
    result = subprocess.run([sys.executable, "-W", "ignore", "-c", code], capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stderr


# ── Accounts ─────────────────────────────────────────────────


async def test_invitation_returns_no_secret(client):
    _, _, headers = await new_member()
    with patch("apps.worker.tasks.notifications._dispatch_smtp_sync", return_value=True):
        response = await client.post(
            "/api/v1/users/invite",
            headers=headers,
            json={"email": f"{uuid4().hex}@example.com", "role": "viewer", "first_name": "A", "last_name": "B"},
        )
    assert response.status_code == 201, response.text
    assert set(response.json()) == {"message", "user_id", "organization_id", "role"}


async def test_rate_limit_blocks_after_the_limit(client):
    from packages.config.settings import settings

    with patch.object(settings, "rate_limit_enabled", True):
        codes = [
            (await client.post("/api/v1/auth/login", json={"email": "nobody@example.com", "password": "wrong"})).status_code
            for _ in range(150)
        ]
    assert 429 in codes
