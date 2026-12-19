"""Phase 10 operations tests: async data export with expiring signed download."""

import asyncio
from datetime import datetime, timezone
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient

from apps.api.main import app
from apps.api.v1.routes.compliance import _sign_export
from tests.conftest import member_token


@pytest.mark.asyncio
async def test_async_export_signed_expiring_protected_download():
    org_id = uuid4()
    other_org_id = uuid4()
    owner_token = await member_token(user_id=uuid4(), org_id=org_id, role="owner")
    other_token = await member_token(user_id=uuid4(), org_id=other_org_id, role="owner")
    viewer_token = await member_token(user_id=uuid4(), org_id=org_id, role="viewer")

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        req_res = await client.post(
            "/api/v1/compliance/export/async?ttl_seconds=600",
            headers={"Authorization": f"Bearer {owner_token}"},
        )
        assert req_res.status_code == 202
        body = req_res.json()
        url = body["download_url"]
        job_id = body["job_id"]

        # Wait briefly for BackgroundTasks to write file (ASGITransport runs it before returning, but allow 0.1s)
        await asyncio.sleep(0.1)

        # Viewer forbidden
        assert (await client.get(url, headers={"Authorization": f"Bearer {viewer_token}"})).status_code == 403

        # Other organization forbidden (signature bound to org_id)
        assert (await client.get(url, headers={"Authorization": f"Bearer {other_token}"})).status_code == 403

        # Tampered signature forbidden
        assert (
            await client.get(url.split("&sig=")[0] + "&sig=bad", headers={"Authorization": f"Bearer {owner_token}"})
        ).status_code == 403

        # Expired link returns 410 Gone
        past = int(datetime.now(timezone.utc).timestamp()) - 10
        past_sig = _sign_export(org_id, uuid4() if False else job_id, past)
        exp_res = await client.get(
            f"/api/v1/compliance/export/download/{job_id}?expires={past}&sig={past_sig}",
            headers={"Authorization": f"Bearer {owner_token}"},
        )
        assert exp_res.status_code == 410

        # Valid owner download succeeds
        dl = await client.get(url, headers={"Authorization": f"Bearer {owner_token}"})
        assert dl.status_code == 200
        assert dl.json()["data"]["organizations"][0]["id"] == str(org_id)
