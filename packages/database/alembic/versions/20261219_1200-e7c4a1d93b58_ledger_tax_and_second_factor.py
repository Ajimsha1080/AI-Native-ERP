"""Ledger postings, sales tax, purchase order approval, period close and second factor.

Revision ID: e7c4a1d93b58
Revises: d5b8f2c07a61
Create Date: 2026-12-19 12:00:00
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

from packages.security.encryption import decrypt_credential, encrypt_credential

revision: str = "e7c4a1d93b58"
down_revision: Union[str, None] = "d5b8f2c07a61"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _columns():
    return [
        ("accounts", sa.Column("system_role", sa.String(30), nullable=True)),
        ("invoices", sa.Column("tax_amount", sa.Numeric(15, 2), nullable=False, server_default="0")),
        ("invoices", sa.Column("customer_id", sa.Uuid(), nullable=True)),
        ("invoice_lines", sa.Column("tax_rate", sa.Numeric(6, 3), nullable=False, server_default="0")),
        ("purchase_orders", sa.Column("created_by_id", sa.Uuid(), nullable=True)),
        ("purchase_orders", sa.Column("approved_by_id", sa.Uuid(), nullable=True)),
        ("purchase_orders", sa.Column("approved_at", sa.DateTime(), nullable=True)),
        ("journal_entries", sa.Column("reversal_of_id", sa.Uuid(), nullable=True)),
        ("organizations", sa.Column("books_closed_through", sa.Date(), nullable=True)),
        ("organizations", sa.Column("direct_approval_limit", sa.Numeric(15, 2), nullable=True)),
        ("users", sa.Column("mfa_recovery_codes", sa.JSON(), nullable=True)),
        ("users", sa.Column("mfa_last_counter", sa.BigInteger(), nullable=True)),
    ]


FOREIGN_KEYS = (
    ("fk_invoices_customer_id", "invoices", "customers", "customer_id", "RESTRICT"),
    ("fk_journal_entries_reversal_of_id", "journal_entries", "journal_entries", "reversal_of_id", "RESTRICT"),
)


def upgrade() -> None:
    # On a new database the first migration has built the tables from the current models
    inspector = sa.inspect(op.get_bind())
    existing = {}
    for table, column in _columns():
        names = existing.setdefault(table, {c["name"] for c in inspector.get_columns(table)})
        if column.name not in names:
            op.add_column(table, column)
    for name, table, target, column, rule in FOREIGN_KEYS:
        if not any(fk["constrained_columns"] == [column] for fk in inspector.get_foreign_keys(table)):
            op.create_foreign_key(name, table, target, [column], ["id"], ondelete=rule)
    if "ix_invoices_customer_id" not in {i["name"] for i in inspector.get_indexes("invoices")}:
        op.create_index("ix_invoices_customer_id", "invoices", ["customer_id"])
    if "uix_account_system_role" not in {i["name"] for i in inspector.get_indexes("accounts")}:
        op.create_index(
            "uix_account_system_role", "accounts", ["organization_id", "system_role", "currency"], unique=True
        )
    if "uix_journal_entry_reversal" not in {i["name"] for i in inspector.get_indexes("journal_entries")}:
        op.create_index("uix_journal_entry_reversal", "journal_entries", ["reversal_of_id"], unique=True)

    op.alter_column("users", "mfa_secret", type_=sa.Text(), existing_type=sa.String(255))
    _convert_secrets(lambda value: encrypt_credential(decrypt_credential(value)))


def _convert_secrets(function) -> None:
    conn = op.get_bind()
    postgres = conn.dialect.name == "postgresql"
    if postgres:
        op.execute("ALTER TABLE users DISABLE ROW LEVEL SECURITY")
    rows = conn.execute(sa.text("SELECT id, mfa_secret FROM users WHERE mfa_secret IS NOT NULL")).all()
    for row_id, secret in rows:
        conn.execute(sa.text("UPDATE users SET mfa_secret = :s WHERE id = :id"), {"s": function(secret), "id": row_id})
    if postgres:
        op.execute("ALTER TABLE users ENABLE ROW LEVEL SECURITY")


def downgrade() -> None:
    _convert_secrets(decrypt_credential)
    op.alter_column("users", "mfa_secret", type_=sa.String(255), existing_type=sa.Text())
    op.drop_index("uix_journal_entry_reversal", "journal_entries")
    op.drop_index("uix_account_system_role", "accounts")
    for table, column in reversed(_columns()):
        op.drop_column(table, column.name)
