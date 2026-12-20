"""Add dedup_key and unique partial matched_payment_id index on bank_statement_lines.

Revision ID: c9d0e1f2a3b4
Revises: b8c9d0e1f2a3
Create Date: 2026-12-20 17:00:00
"""

from alembic import op
import sqlalchemy as sa

revision = "c9d0e1f2a3b4"
down_revision = "b8c9d0e1f2a3"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    cols = {c["name"] for c in inspector.get_columns("bank_statement_lines")}
    uqs = {u["name"] for u in inspector.get_unique_constraints("bank_statement_lines")}
    idxs = {i["name"] for i in inspector.get_indexes("bank_statement_lines")}

    if "dedup_key" not in cols:
        op.add_column("bank_statement_lines", sa.Column("dedup_key", sa.String(length=64), nullable=True))
    if "uix_bank_stmt_line_org_dedup" not in uqs:
        op.create_unique_constraint(
            "uix_bank_stmt_line_org_dedup",
            "bank_statement_lines",
            ["organization_id", "dedup_key"],
        )

    # Safe for existing data: if a payment was previously matched to multiple bank lines,
    # keep the earliest line matched and unmatch the duplicate references before adding the unique index.
    op.execute(
        """
        WITH ranked AS (
            SELECT id,
                   ROW_NUMBER() OVER (
                       PARTITION BY organization_id, matched_payment_id
                       ORDER BY created_at ASC, id ASC
                   ) AS rn
            FROM bank_statement_lines
            WHERE matched_payment_id IS NOT NULL
        )
        UPDATE bank_statement_lines b
        SET matched_payment_id = NULL, match_type = NULL
        FROM ranked r
        WHERE b.id = r.id AND r.rn > 1
        """
    )
    if "uix_bank_stmt_line_org_payment" not in idxs:
        op.create_index(
            "uix_bank_stmt_line_org_payment",
            "bank_statement_lines",
            ["organization_id", "matched_payment_id"],
            unique=True,
            postgresql_where=sa.text("matched_payment_id IS NOT NULL"),
        )


def downgrade() -> None:
    op.drop_index("uix_bank_stmt_line_org_payment", table_name="bank_statement_lines")
    op.drop_constraint("uix_bank_stmt_line_org_dedup", "bank_statement_lines", type_="unique")
    op.drop_column("bank_statement_lines", "dedup_key")
