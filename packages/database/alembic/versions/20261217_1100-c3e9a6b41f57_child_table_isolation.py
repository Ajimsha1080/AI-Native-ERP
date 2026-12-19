"""Isolate child tables by the tenant of their parent.

Tables such as knowledge_chunks or connector_configs have no organization_id, so they had
no Row-Level Security at all: a query that forgot to join the parent returned the rows of
every tenant. Each policy below asks whether the parent row is visible. The parent's own
policy answers that for the current tenant.

Revision ID: c3e9a6b41f57
Revises: b7d2e5f81a34
Create Date: 2026-12-17 11:00:00
"""
from typing import Sequence, Union

from alembic import op

revision: str = "c3e9a6b41f57"
down_revision: Union[str, None] = "b7d2e5f81a34"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# child table: (foreign key column, parent table)
PARENTS = {
    "action_execution_logs": ("action_id", "actions"),
    "agent_executions": ("agent_id", "agents"),
    "agent_tools": ("agent_id", "agents"),
    "approvals": ("action_id", "actions"),
    "connector_configs": ("connector_id", "connectors"),
    "connector_sync_logs": ("connector_id", "connectors"),
    "document_versions": ("document_id", "documents"),
    "integration_connections": ("integration_id", "integrations"),
    "knowledge_chunks": ("knowledge_document_id", "knowledge_documents"),
    "knowledge_documents": ("document_id", "documents"),
    "tool_permissions": ("tool_id", "tools"),
    "workflow_executions": ("workflow_id", "workflows"),
    "workflow_step_executions": ("workflow_execution_id", "workflow_executions"),
    "workflow_steps": ("workflow_id", "workflows"),
}


def upgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    for table, (column, parent) in PARENTS.items():
        visible = f"EXISTS (SELECT 1 FROM {parent} p WHERE p.id = {table}.{column})"
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(f"DROP POLICY IF EXISTS tenant_isolation ON {table}")
        op.execute(f"CREATE POLICY tenant_isolation ON {table} FOR ALL USING ({visible}) WITH CHECK ({visible})")


def downgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    for table in PARENTS:
        op.execute(f"DROP POLICY IF EXISTS tenant_isolation ON {table}")
        op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY")
