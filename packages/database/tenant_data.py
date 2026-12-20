"""Export and erasure of everything stored for one organization."""

from datetime import datetime, timedelta, timezone
from pathlib import Path
import shutil
from typing import Any, Dict, List, Optional
from uuid import UUID

from sqlalchemy import Table, delete, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.schema import sort_tables_and_constraints

from packages.database.core import CHILD_TABLE_PARENTS
from packages.database.models import Organization
from packages.database.models.base import Base
from packages.database.tenant_context import set_tenant_context

# Days between the owner's request and the erasure, in which support can still undo it
ERASURE_DELAY_DAYS = 30

# Secrets, and data that is only meaningful to this software
_EXCLUDED_COLUMNS = {
    "password_hash", "mfa_secret", "mfa_recovery_codes", "mfa_last_counter", "token_hash", "api_key", "api_secret",
    "oauth_token", "password", "webhook_secret", "auth_config", "configuration", "connection_config", "source_config",
    "encryption_key_id", "last_sync_token", "embedding",
}


def _tenant_condition(table: Table, organization_id: UUID) -> Any:
    """Condition that limits a table to one organization, or None for tables without tenant data."""
    if "organization_id" in table.c:
        return table.c.organization_id == organization_id
    if table.name not in CHILD_TABLE_PARENTS:
        return None
    column, parent_name = CHILD_TABLE_PARENTS[table.name]
    parent = Base.metadata.tables[parent_name]
    return table.c[column].in_(select(parent.c.id).where(_tenant_condition(parent, organization_id)))


async def export_organization(session: AsyncSession, organization_id: UUID) -> Dict[str, List[Dict[str, Any]]]:
    """All rows of the organization by table, without secrets."""
    result: Dict[str, List[Dict[str, Any]]] = {}
    organizations = Base.metadata.tables["organizations"]
    for table in Base.metadata.tables.values():
        condition = (
            organizations.c.id == organization_id if table is organizations else _tenant_condition(table, organization_id)
        )
        if condition is None:
            continue
        columns = [column for column in table.c if column.name not in _EXCLUDED_COLUMNS]
        rows = (await session.execute(select(*columns).where(condition))).mappings().all()
        if rows:
            result[table.name] = [dict(row) for row in rows]
    return result


def erasure_due(organization: Organization, now: Optional[datetime] = None) -> bool:
    requested = (organization.settings or {}).get("deleted_at")
    if organization.status != "archived" or not requested:
        return False
    return datetime.fromisoformat(requested) + timedelta(days=ERASURE_DELAY_DAYS) <= (now or datetime.now(timezone.utc))


async def erase_organization(session: AsyncSession, organization_id: UUID) -> None:
    """Delete the organization and all its rows permanently. The caller commits."""
    await set_tenant_context(session, organization_id)
    *ordered, (_, cyclic) = sort_tables_and_constraints(list(Base.metadata.tables.values()))
    # Tables that refer to each other cannot be ordered; take out the optional references first
    for constraint in cyclic:
        table = constraint.table
        condition = _tenant_condition(table, organization_id)
        optional = [column for column in constraint.columns if column.nullable and column.name != "organization_id"]
        if condition is not None and optional:
            await session.execute(update(table).where(condition).values({column: None for column in optional}))
    # Rows reversed by a later entry would block the deletion of that entry
    entries = Base.metadata.tables["journal_entries"]
    await session.execute(
        update(entries).where(_tenant_condition(entries, organization_id)).values(reversal_of_id=None)
    )
    for table, _ in reversed(ordered):
        condition = _tenant_condition(table, organization_id)
        if condition is not None and table.name != "organizations":
            await session.execute(delete(table).where(condition))
    organizations = Base.metadata.tables["organizations"]
    await session.execute(delete(organizations).where(organizations.c.id == organization_id))
    await session.execute(text("SELECT set_config('app.tenant_id', '', true)"))
    await _purge_tenant_artifacts(organization_id)


async def _purge_tenant_artifacts(organization_id: UUID) -> None:
    """Remove any uploaded files, in-memory caches, and Redis keys for an erased organization."""
    from packages.agents.memory import MemoryManager
    from packages.config import get_settings
    from packages.rag.tenant_index import tenant_index
    from packages.storage import object_store

    settings = get_settings()
    object_store.delete_tenant_prefix(organization_id)
    org_upload_dir = Path(settings.upload_dir) / str(organization_id)
    if org_upload_dir.exists():
        shutil.rmtree(org_upload_dir, ignore_errors=True)

    tenant_index.drop(organization_id)
    MemoryManager.clear_tenant_memory(organization_id)

    try:
        import redis.asyncio as aioredis
        client = aioredis.from_url(settings.redis_url, decode_responses=True, socket_connect_timeout=0.5)
        try:
            pattern = f"*{organization_id}*"
            keys = [k async for k in client.scan_iter(match=pattern, count=100)]
            if keys:
                await client.delete(*keys)
        finally:
            await client.aclose()
    except Exception:
        pass
