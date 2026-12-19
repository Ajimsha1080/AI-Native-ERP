"""Phase 7 and Phase 8 schema: vendor bills, credit notes, refunds, customer returns, product currency.

Revision ID: f8a2c3d4e5b6
Revises: e7c4a1d93b58
Create Date: 2026-12-19 15:00:00
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "f8a2c3d4e5b6"
down_revision: Union[str, None] = "e7c4a1d93b58"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _new_columns():
    return [
        ("products", sa.Column("currency", sa.String(3), nullable=False, server_default="USD")),
        ("vendors", sa.Column("is_active", sa.Integer(), nullable=False, server_default="1")),
        ("customers", sa.Column("is_active", sa.Integer(), nullable=False, server_default="1")),
        ("sales_order_lines", sa.Column("quantity_shipped", sa.Numeric(15, 4), nullable=False, server_default="0")),
    ]


def upgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    existing_tables = set(inspector.get_table_names())

    if conn.dialect.name == "postgresql":
        op.execute("ALTER TYPE orderstatus ADD VALUE IF NOT EXISTS 'partially_shipped'")

    for table, column in _new_columns():
        if table in existing_tables:
            cols = {c["name"] for c in inspector.get_columns(table)}
            if column.name not in cols:
                op.add_column(table, column)

    # Create new tables if upgrading an existing DB (on fresh DBs 0001 creates all tables from metadata)
    new_tables = [
        "vendor_bills",
        "vendor_bill_lines",
        "vendor_payments",
        "credit_notes",
        "credit_note_lines",
        "refunds",
        "customer_returns",
        "customer_return_lines",
    ]
    from packages.database.models.base import Base
    for tname in new_tables:
        if tname not in existing_tables and tname in Base.metadata.tables:
            Base.metadata.tables[tname].create(bind=conn, checkfirst=True)
            if conn.dialect.name == "postgresql":
                op.execute(f"ALTER TABLE {tname} ENABLE ROW LEVEL SECURITY")
                op.execute(f"ALTER TABLE {tname} FORCE ROW LEVEL SECURITY")
                op.execute(
                    f"CREATE POLICY tenant_isolation_{tname} ON {tname} "
                    f"USING (organization_id = current_setting('app.tenant_id', true)::uuid) "
                    f"WITH CHECK (organization_id = current_setting('app.tenant_id', true)::uuid)"
                )

    # Ensure PostgreSQL enums exist if needed
    _ = postgresql.ENUM


def downgrade() -> None:
    pass
