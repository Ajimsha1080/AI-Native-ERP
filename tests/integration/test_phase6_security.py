"""Phase 6 security and privacy regression tests."""

import csv
import io
from pathlib import Path
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from apps.api.main import app
from packages.agents.memory import MemoryManager
from packages.config import get_settings
from packages.database.core import async_session_scope
from packages.database.models import AuditEvent, AuditEventType, Organization, User
from packages.database.tenant_context import set_tenant_context
from packages.database.tenant_data import erase_organization
from packages.rag.tenant_index import tenant_index
from tests.conftest import member_token


@pytest.mark.asyncio
async def test_cookie_auth_and_csrf_protection():
    org_id = uuid4()
    user_id = uuid4()
    token = await member_token(user_id=user_id, org_id=org_id, role="manager")

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        client.cookies.set("access_token", token)

        # GET works with HttpOnly cookie
        me_res = await client.get("/api/v1/auth/me")
        assert me_res.status_code == 200

        # State-changing POST without CSRF token fails with 403
        no_csrf = await client.post("/api/v1/hr/departments", json={"name": "Ops", "code": "OPS"})
        assert no_csrf.status_code == 403
        assert "CSRF" in no_csrf.json()["detail"]

        # Mismatched CSRF token fails with 403
        client.cookies.set("csrf_token", "expected-csrf-token")
        bad_csrf = await client.post(
            "/api/v1/hr/departments",
            json={"name": "Ops", "code": "OPS"},
            headers={"X-CSRF-Token": "wrong-token"},
        )
        assert bad_csrf.status_code == 403

        # Matching CSRF token succeeds
        ok_csrf = await client.post(
            "/api/v1/hr/departments",
            json={"name": "Ops", "code": "OPS"},
            headers={"X-CSRF-Token": "expected-csrf-token"},
        )
        assert ok_csrf.status_code == 201


@pytest.mark.asyncio
async def test_csv_audit_export_escapes_formulas():
    org_id = uuid4()
    user_id = uuid4()
    token = await member_token(user_id=user_id, org_id=org_id, role="admin")

    async with async_session_scope() as session:
        await set_tenant_context(session, org_id)
        session.add(
            AuditEvent(
                organization_id=org_id,
                user_id=user_id,
                user_email="=attacker@example.com",
                event_type=AuditEventType.SETTINGS_UPDATE,
                event_name="+CMD|'/C calc'!A0",
                description="@SUM(1+1)",
            )
        )
        await session.commit()

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        res = await client.get(
            "/api/v1/compliance/audit-export?format=csv",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert res.status_code == 200
        rows = list(csv.reader(io.StringIO(res.text)))
        assert len(rows) >= 2
        data_row = rows[1]
        assert data_row[2].startswith("'=attacker@example.com")
        assert data_row[4].startswith("'+CMD")
        assert data_row[5].startswith("'@SUM")


@pytest.mark.asyncio
async def test_unified_org_export_and_delete():
    org_id = uuid4()
    owner_id = uuid4()
    owner_token = await member_token(user_id=owner_id, org_id=org_id, role="owner")

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        headers = {"Authorization": f"Bearer {owner_token}"}

        exp = await client.get(f"/api/v1/organizations/{org_id}/export", headers=headers)
        assert exp.status_code == 200
        payload = exp.json()
        assert "export_metadata" in payload
        assert payload["data"]["organizations"][0]["id"] == str(org_id)

        closed = await client.delete(f"/api/v1/organizations/{org_id}", headers=headers)
        assert closed.status_code == 200
        body = closed.json()
        assert body["status"] == "scheduled"
        assert "erase_after" in body

    async with async_session_scope() as session:
        await set_tenant_context(session, org_id)
        org = (await session.execute(select(Organization).where(Organization.id == org_id))).scalar_one()
        user = (await session.execute(select(User).where(User.id == owner_id))).scalar_one()
        assert org.status == "archived"
        assert "deleted_at" in (org.settings or {})
        assert user.is_active is False


@pytest.mark.asyncio
async def test_erasure_removes_files_and_cached_data():
    org_id = uuid4()
    await member_token(user_id=uuid4(), org_id=org_id, role="owner")

    settings = get_settings()
    org_dir = Path(settings.upload_dir) / str(org_id)
    org_dir.mkdir(parents=True, exist_ok=True)
    test_file = org_dir / "secret.txt"
    test_file.write_text("sensitive", encoding="utf-8")

    tenant_index._engines[org_id] = (1, object())  # type: ignore[assignment]
    mem = MemoryManager.get_memory_for_agent("finance", str(org_id))
    mem.remember_entity_fact("customer", "c1", "note", "private")

    async with async_session_scope() as session:
        await erase_organization(session, org_id)
        await session.commit()

    assert not org_dir.exists()
    assert org_id not in tenant_index._engines
    stats = MemoryManager.get_tenant_stats(str(org_id))
    assert stats["agents_active"] == 0
    assert stats["entity_profiles"] == 0


@pytest.mark.asyncio
async def test_viewer_cannot_access_hr_or_exports():
    org_id = uuid4()
    viewer_id = uuid4()
    viewer_token = await member_token(user_id=viewer_id, org_id=org_id, role="viewer")
    manager_token = await member_token(user_id=uuid4(), org_id=org_id, role="manager")

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        v_headers = {"Authorization": f"Bearer {viewer_token}"}
        m_headers = {"Authorization": f"Bearer {manager_token}"}

        assert (await client.get("/api/v1/hr/employees", headers=v_headers)).status_code == 403
        assert (await client.get("/api/v1/hr/departments", headers=v_headers)).status_code == 403
        assert (await client.get("/api/v1/hr/leave-requests", headers=v_headers)).status_code == 403
        assert (await client.get("/api/v1/compliance/export", headers=v_headers)).status_code == 403
        assert (await client.get(f"/api/v1/organizations/{org_id}/export", headers=v_headers)).status_code == 403

        mgr_res = await client.get("/api/v1/hr/employees", headers=m_headers)
        assert mgr_res.status_code == 200
