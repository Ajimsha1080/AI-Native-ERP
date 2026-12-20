"""Drives the HTTP API the way the web app does, with a fake AI model and fake providers."""

import json
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import httpx
import pytest
from httpx import ASGITransport, AsyncClient

from apps.api.main import app
from packages.config.settings import settings
from packages.connectors.generic_rest import GenericRestConnector
from tests.conftest import member_token

API = "/api/v1"


@pytest.fixture
async def client():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
        yield http


async def login(role="owner", org_id=None):
    org_id = org_id or uuid4()
    return org_id, {"Authorization": f"Bearer {await member_token(uuid4(), org_id, role)}"}


def model_answer(content=None, tool=None, arguments="{}"):
    calls = [SimpleNamespace(id="c1", function=SimpleNamespace(name=tool, arguments=arguments))] if tool else None
    message = SimpleNamespace(content=content, tool_calls=calls, role="assistant")
    return SimpleNamespace(choices=[SimpleNamespace(message=message)], usage=None)


async def make_product(client, headers, sku="P-1"):
    response = await client.post(
        f"{API}/inventory/products", headers=headers, json={"sku": sku, "name": "Bolt", "unit_price": 2, "cost_price": 1}
    )
    assert response.status_code == 201, response.text
    return response.json()


async def test_agent_lifecycle(client):
    org_id, headers = await login()
    _, outsider = await login()
    _, viewer = await login("viewer", org_id)
    body = {"name": "Stock helper", "slug": "stock", "type": "inventory"}
    created = await client.post(f"{API}/agents", headers=headers, json=body)
    assert created.status_code == 201, created.text
    url = f"{API}/agents/{created.json()['agent']['id']}"

    assert (await client.post(f"{API}/agents", headers=viewer, json=body)).status_code == 403
    assert (await client.get(url, headers=outsider)).status_code == 404
    assert (await client.get(f"{API}/agents/not-a-uuid", headers=headers)).status_code == 400
    assert "inventory" in (await client.get(f"{API}/agents/types", headers=headers)).json()
    assert (await client.get(f"{API}/agents", headers=headers)).json()["total"] == 1
    assert (await client.put(url, headers=headers, json={"status": "paused"})).json()["status"] == "paused"
    assert (await client.post(f"{url}/execute", headers=headers, json={"prompt": "Hi"})).status_code == 409
    assert (await client.put(url, headers=headers, json={"status": "active"})).status_code == 200

    # No model configured: a failed run with the reason, never an invented answer
    run = (await client.post(f"{url}/execute", headers=headers, json={"prompt": "How much stock?"})).json()
    assert (run["status"], run["output"]) == ("failed", None)
    assert "No AI model" in run["error_message"]

    # An agent without assigned tools may read but not change anything
    await make_product(client, headers)
    answers = iter(
        [model_answer(tool="get_inventory"), model_answer(tool="adjust_stock", arguments='{"delta": 5}'), model_answer("One product.")]
    )

    async def completion(**_):
        return next(answers)

    with patch.object(settings, "openai_api_key", "sk-test"), patch(
        "litellm.acompletion", side_effect=completion
    ):
        run = (await client.post(f"{url}/execute", headers=headers, json={"prompt": "How much stock?"})).json()
    assert (run["status"], run["output"]) == ("completed", "One product.")
    assert "error" in run["execution_steps"][1]
    assert (await client.get(f"{API}/actions", headers=headers)).json()["items"] == []
    assert (await client.get(f"{url}/executions", headers=headers)).json()["total"] == 2
    assert (await client.delete(url, headers=headers)).status_code == 204


async def test_agent_tool_permissions(client):
    """Nothing in the API could give an agent a tool, so no agent could ever propose a change."""
    org_id, headers = await login()
    _, manager = await login("manager", org_id)
    _, outsider = await login()
    product = await make_product(client, headers)
    warehouse = (await client.post(f"{API}/inventory/warehouses", headers=headers, json={"name": "Main", "code": "M"})).json()
    agent = (await client.post(f"{API}/agents", headers=headers, json={"name": "A", "slug": "a", "type": "inventory"})).json()
    url = f"{API}/agents/{agent['agent']['id']}"

    def allowed(response):
        assert response.status_code == 200, response.text
        return {tool["name"] for tool in response.json() if tool["allowed"]}

    assert "adjust_stock" not in allowed(await client.get(f"{url}/tools", headers=headers))
    assert (await client.put(f"{url}/tools", headers=manager, json={"tools": []})).status_code == 403
    assert (await client.put(f"{url}/tools", headers=outsider, json={"tools": []})).status_code == 404
    assert (await client.put(f"{url}/tools", headers=headers, json={"tools": ["rm"]})).status_code == 422
    assert allowed(await client.put(f"{url}/tools", headers=headers, json={"tools": []})) == set()
    chosen = {"get_inventory", "adjust_stock"}
    assert allowed(await client.put(f"{url}/tools", headers=headers, json={"tools": sorted(chosen)})) == chosen
    assert {t["name"] for t in (await client.get(f"{API}/tools/builtin", headers=headers)).json()} > chosen

    arguments = json.dumps({"product_id": product["id"], "warehouse_id": warehouse["id"], "delta": 5, "reason": "count"})
    answers = iter([model_answer(tool="adjust_stock", arguments=arguments), model_answer("Proposed.")])

    async def completion(**_):
        return next(answers)

    with patch.object(settings, "openai_api_key", "sk-test"), patch("litellm.acompletion", side_effect=completion):
        run = (await client.post(f"{url}/execute", headers=headers, json={"prompt": "Add 5 bolts"})).json()
    assert run["status"] == "completed", run
    actions = (await client.get(f"{API}/actions", headers=headers)).json()["items"]
    assert len(actions) == 1
    assert (await client.get(f"{API}/inventory/stock/levels", headers=headers)).json() == []


async def test_tool_lifecycle(client):
    _, headers = await login()
    _, outsider = await login()
    body = {"name": "Inventory", "slug": "get_inventory", "category": "erp", "implementation_type": "internal"}
    created = await client.post(f"{API}/tools/", headers=headers, json=body)
    assert created.status_code == 201, created.text
    url = f"{API}/tools/{created.json()['id']}"
    assert (await client.post(f"{url}/execute", headers=headers, json={"inputs": {}})).status_code == 409
    assert (await client.post(f"{url}/enable", headers=headers)).status_code == 200
    product = await make_product(client, headers)
    warehouse = await client.post(f"{API}/inventory/warehouses", headers=headers, json={"name": "Main", "code": "M"})
    adjusted = await client.post(
        f"{API}/inventory/stock/adjust",
        headers=headers,
        json={"product_id": product["id"], "warehouse_id": warehouse.json()["id"], "delta": 3, "movement_type": "adjustment"},
    )
    assert adjusted.status_code < 300, adjusted.text
    result = await client.post(f"{url}/execute", headers=headers, json={"inputs": {}})
    assert result.status_code == 200, result.text
    assert "P-1" in result.text
    assert (await client.get(url, headers=outsider)).status_code == 404
    for path in ("/", "/categories", "/stats"):
        assert (await client.get(f"{API}/tools{path}", headers=headers)).status_code == 200
    assert (await client.put(url, headers=headers, json={"description": "Stock"})).json()["description"] == "Stock"
    assert (await client.post(f"{url}/validate", headers=headers)).status_code == 200
    assert (await client.post(f"{url}/disable", headers=headers)).status_code == 200
    assert (await client.delete(url, headers=headers)).status_code == 204


async def test_connector_lifecycle(client):
    _, headers = await login()
    _, outsider = await login()
    secret = "super-secret-key"
    body = {"name": "Warehouse", "integration_type": "custom", "credentials": {"base_url": "https://erp.example.com", "api_key": secret}}

    async def healthy(self):
        return {"status": "Healthy", "latency_ms": 1}

    async def sync(self, **_):
        return {"records_processed": 7, "status": "completed"}

    async def unreachable(self):
        raise httpx.ConnectError("no route")

    with patch.object(GenericRestConnector, "test_connection", unreachable):
        failed = await client.post(f"{API}/connectors", headers=headers, json=body)
    assert failed.status_code >= 400
    assert (await client.get(f"{API}/connectors", headers=headers)).json() == []

    with patch.object(GenericRestConnector, "test_connection", healthy), patch.object(GenericRestConnector, "sync", sync):
        created = await client.post(f"{API}/connectors", headers=headers, json=body)
        assert created.status_code == 201, created.text
        url = f"{API}/connectors/{created.json()['id']}"
        synced = (await client.post(f"{url}/sync", headers=headers)).json()
        assert (synced["ok"], synced["records_read"]) == (True, 7)
        assert (await client.post(f"{url}/sync", headers=outsider)).status_code == 404
    listed = await client.get(f"{API}/connectors", headers=headers)
    assert secret not in listed.text
    assert (await client.delete(url, headers=headers)).status_code in (200, 204)


async def test_workflow_lifecycle(client):
    org_id, headers = await login()
    _, viewer = await login("viewer", org_id)
    _, approver = await login("manager", org_id)
    product = await make_product(client, headers)
    warehouse = (await client.post(f"{API}/inventory/warehouses", headers=headers, json={"name": "Main", "code": "M"})).json()
    steps = [
        {"name": "look", "tool": "get_inventory"},
        {"name": "count", "tool": "adjust_stock",
         "inputs": {"product_id": product["id"], "warehouse_id": warehouse["id"], "delta": 4, "reason": "count"}},
    ]
    body = {"name": "Stock take", "category": "inventory", "steps": steps}
    assert (await client.post(f"{API}/workflows", headers=viewer, json=body)).status_code == 403
    created = await client.post(f"{API}/workflows", headers=headers, json=body)
    assert created.status_code == 201, created.text
    url = f"{API}/workflows/{created.json()['id']}"
    run = (await client.post(f"{url}/execute", headers=headers, json={})).json()
    assert (run["status"], run["steps_completed"]) == ("completed", 2)
    action_id = run["result"]["results"]["count"]["action_id"]
    assert (await client.get(f"{API}/actions/{action_id}", headers=headers)).status_code == 200
    assert (await client.get(f"{API}/actions/approvals-queue", headers=headers)).status_code == 200
    assert (await client.post(f"{API}/actions/{action_id}/reject", headers=approver, json={"reason": "no"})).status_code == 200
    levels = (await client.get(f"{API}/inventory/stock/levels", headers=headers)).json()
    assert not levels
    assert len((await client.get(f"{url}/executions", headers=headers)).json()) == 1
    assert (await client.delete(url, headers=headers)).status_code == 204


async def test_dashboards_with_data(client):
    """The knowledge dashboard crashed as soon as the first document existed."""
    org_id, headers = await login()
    await make_product(client, headers)
    from unittest.mock import patch
    from apps.worker.tasks.knowledge import process_document_task
    from packages.config.settings import settings

    with patch("apps.worker.tasks.knowledge.process_document_task.delay") as mock_delay:
        up = await client.post(f"{API}/knowledge/upload", headers=headers, files={"file": ("sop.txt", b"Check the stock weekly.")})
    assert up.status_code == 202
    with patch("apps.worker.tasks.knowledge.embedding_service.embed_documents", return_value=[[0.1] * settings.embedding_dimension]):
        await process_document_task.run(**mock_delay.call_args.kwargs)
    await client.post(f"{API}/agents", headers=headers, json={"name": "A", "slug": "a", "type": "finance"})
    for page in ("home", "finance", "inventory", "procurement", "sales", "knowledge", "audit", "security", "operations", "activity"):
        response = await client.get(f"{API}/dashboard/{page}", headers=headers)
        assert response.status_code == 200, (page, response.text)
    knowledge = (await client.get(f"{API}/dashboard/knowledge", headers=headers)).json()
    assert knowledge["documents"][0]["size"] == 23
    permissions = (await client.get(f"{API}/dashboard/security", headers=headers)).json()["permissions"]
    assert permissions[0]["agent"] == "A" and permissions[0]["write_tools"] == []
    analytics = (await client.get(f"{API}/dashboard/analytics?days=7", headers=headers)).json()
    assert len(analytics["series"]) == 7
    asked = await client.post(f"{API}/knowledge/query", headers=headers, json={"question": "How often is stock checked?"})
    assert asked.status_code == 200, asked.text
    assert (await client.get(f"{API}/knowledge/search?q=stock", headers=headers)).status_code == 200


async def test_organization_update(client):
    org_id, headers = await login()
    _, manager = await login("manager", org_id)
    _, outsider = await login()
    url = f"{API}/organizations/{org_id}"
    assert (await client.patch(url, headers=headers, json={"name": "New name"})).json()["name"] == "New name"
    assert (await client.patch(url, headers=manager, json={"name": "Other"})).status_code == 403
    assert (await client.patch(url, headers=outsider, json={"name": "Other"})).status_code == 404
    assert (await client.patch(url, headers=headers, json={"plan": "enterprise"})).status_code == 422
    for path in ("workspaces", "business-units", "teams", "users", "export"):
        assert (await client.get(f"{url}/{path}", headers=headers)).status_code == 200


async def test_failed_login_is_recorded(client):
    email, password = f"{uuid4().hex}@example.com", "SecurePassword#2026"
    with patch("apps.worker.tasks.notifications._dispatch_smtp_sync", return_value=True):
        registered = await client.post(
            f"{API}/auth/register",
            json={"email": email, "password": password, "first_name": "A", "last_name": "B", "organization_name": f"Org {email[:8]}"},
        )
    assert registered.status_code == 201, registered.text
    assert (await client.post(f"{API}/auth/login", json={"email": email, "password": "wrong"})).status_code == 401
    tokens = (await client.post(f"{API}/auth/login", json={"email": email, "password": password})).json()
    headers = {"Authorization": f"Bearer {tokens['access_token']}"}
    kpis = (await client.get(f"{API}/dashboard/security", headers=headers)).json()["kpis"]
    assert next(k["value"] for k in kpis if k["label"].startswith("Failed Logins")) == "1"

    # A refresh token works once; using it again ends the session
    refreshed = await client.post(f"{API}/auth/refresh", json={"refresh_token": tokens["refresh_token"]})
    assert refreshed.status_code == 200
    assert (await client.post(f"{API}/auth/refresh", json={"refresh_token": tokens["refresh_token"]})).status_code == 401
    assert (
        await client.post(f"{API}/auth/refresh", json={"refresh_token": refreshed.json()["refresh_token"]})
    ).status_code == 401
