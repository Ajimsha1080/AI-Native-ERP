"""Add tenant-isolated tables for bank reconciliation, FX rates, budgets, and fixed assets.

Revision ID: b8c9d0e1f2a3
Revises: a7b8c9d0e1f2
Create Date: 2026-12-20 15:40:00
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "b8c9d0e1f2a3"
down_revision: Union[str, None] = "a7b8c9d0e1f2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLES = ["bank_statement_lines", "fx_rates", "budgets", "fixed_assets"]


def upgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    existing = set(inspector.get_table_names())

    if "bank_statement_lines" not in existing:
        op.create_table(
            "bank_statement_lines",
            sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("statement_date", sa.Date(), nullable=False),
            sa.Column("description", sa.Text(), nullable=False),
            sa.Column("amount", sa.Numeric(precision=15, scale=2), nullable=False),
            sa.Column("currency", sa.String(length=3), nullable=False),
            sa.Column("reference", sa.String(length=255), nullable=True),
            sa.Column("matched_payment_id", postgresql.UUID(as_uuid=True), nullable=True),
            sa.Column("match_type", sa.String(length=20), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=False),
            sa.Column("updated_at", sa.DateTime(), nullable=False),
            sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.ForeignKeyConstraint(["matched_payment_id"], ["payments.id"], ondelete="SET NULL"),
            sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index("ix_bank_stmt_line_org_date", "bank_statement_lines", ["organization_id", "statement_date"])
        op.create_index(
            op.f("ix_bank_statement_lines_organization_id"), "bank_statement_lines", ["organization_id"]
        )

    if "fx_rates" not in existing:
        op.create_table(
            "fx_rates",
            sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("rate_date", sa.Date(), nullable=False),
            sa.Column("from_currency", sa.String(length=3), nullable=False),
            sa.Column("to_currency", sa.String(length=3), nullable=False),
            sa.Column("rate", sa.Numeric(precision=18, scale=6), nullable=False),
            sa.Column("created_at", sa.DateTime(), nullable=False),
            sa.Column("updated_at", sa.DateTime(), nullable=False),
            sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.CheckConstraint("rate > 0", name="chk_fx_rate_positive"),
            sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint(
                "organization_id", "rate_date", "from_currency", "to_currency", name="uix_fx_rate_org_date_pair"
            ),
        )
        op.create_index("ix_fx_rate_org_date", "fx_rates", ["organization_id", "rate_date"])
        op.create_index(op.f("ix_fx_rates_organization_id"), "fx_rates", ["organization_id"])

    if "budgets" not in existing:
        op.create_table(
            "budgets",
            sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("account_code", sa.String(length=20), nullable=False),
            sa.Column("period", sa.String(length=20), nullable=False),
            sa.Column("currency", sa.String(length=3), nullable=False),
            sa.Column("amount", sa.Numeric(precision=15, scale=2), nullable=False),
            sa.Column("created_at", sa.DateTime(), nullable=False),
            sa.Column("updated_at", sa.DateTime(), nullable=False),
            sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.CheckConstraint("amount >= 0", name="chk_budget_amount_non_negative"),
            sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint(
                "organization_id", "account_code", "period", "currency", name="uix_budget_org_acct_period_curr"
            ),
        )
        op.create_index(op.f("ix_budgets_organization_id"), "budgets", ["organization_id"])

    if "fixed_assets" not in existing:
        op.create_table(
            "fixed_assets",
            sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("name", sa.String(length=255), nullable=False),
            sa.Column("purchase_date", sa.Date(), nullable=False),
            sa.Column("cost", sa.Numeric(precision=15, scale=2), nullable=False),
            sa.Column("salvage_value", sa.Numeric(precision=15, scale=2), nullable=False),
            sa.Column("useful_life_months", sa.Integer(), nullable=False),
            sa.Column("currency", sa.String(length=3), nullable=False),
            sa.Column("created_at", sa.DateTime(), nullable=False),
            sa.Column("updated_at", sa.DateTime(), nullable=False),
            sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.CheckConstraint("cost >= 0", name="chk_fa_cost_non_negative"),
            sa.CheckConstraint("salvage_value >= 0 AND salvage_value <= cost", name="chk_fa_salvage_bounds"),
            sa.CheckConstraint("useful_life_months > 0", name="chk_fa_life_positive"),
            sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index(op.f("ix_fixed_assets_organization_id"), "fixed_assets", ["organization_id"])

    if conn.dialect.name == "postgresql":
        for tname in TABLES:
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
