"""Add tenant-isolated tables for bank reconciliation, FX rates, budgets, and fixed assets.

Revision ID: b8c9d0e1f2a3
Revises: a7b8c9d0e1f2
Create Date: 2026-12-20 15:40:00
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "b8c9d0e1f2a3"
down_revision: Union[str, None] = "a7b8c9d0e1f2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLES = ["bank_statement_lines", "fx_rates", "budgets", "fixed_assets"]


def upgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    existing = set(inspector.get_table_names())
    from packages.database.models.base import Base

    for tname in TABLES:
        if tname not in existing and tname in Base.metadata.tables:
            Base.metadata.tables[tname].create(bind=conn, checkfirst=True)
        if conn.dialect.name == "postgresql":
            op.execute(f"ALTER TABLE {tname} ENABLE ROW LEVEL SECURITY")
            op.execute(f"ALTER TABLE {tname} FORCE ROW LEVEL SECURITY")
            op.execute(f"DROP POLICY IF EXISTS tenant_isolation_{tname} ON {tname}")
            op.execute(
                f"CREATE POLICY tenant_isolation_{tname} ON {tname} "
                f"USING (organization_id = current_setting('app.tenant_id', true)::uuid) "
                f"WITH CHECK (organization_id = current_setting('app.tenant_id', true)::uuid)"
            )


def downgrade() -> None:
    for tname in reversed(TABLES):
        op.drop_table(tname)
