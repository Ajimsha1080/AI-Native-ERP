"""Add unit_cost_shipped and cost_currency to sales_order_lines.

Revision ID: a7b8c9d0e1f2
Revises: f8a2c3d4e5b6
Create Date: 2026-12-20 04:20:00
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "a7b8c9d0e1f2"
down_revision: Union[str, None] = "f8a2c3d4e5b6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    cols = {c["name"] for c in insp.get_columns("sales_order_lines")}
    if "unit_cost_shipped" not in cols:
        op.add_column("sales_order_lines", sa.Column("unit_cost_shipped", sa.Numeric(15, 4), nullable=True))
    if "cost_currency" not in cols:
        op.add_column("sales_order_lines", sa.Column("cost_currency", sa.String(3), nullable=True))


def downgrade() -> None:
    op.drop_column("sales_order_lines", "cost_currency")
    op.drop_column("sales_order_lines", "unit_cost_shipped")
