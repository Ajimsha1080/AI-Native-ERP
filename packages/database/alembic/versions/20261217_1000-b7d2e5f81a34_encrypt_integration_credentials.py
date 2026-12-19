"""Store integration credentials encrypted.

integration_connections kept API keys, passwords and tokens in plain text, although the
columns were described as encrypted. This changes them to text columns and encrypts the
values that are already there with ENCRYPTION_KEY (or SECRET_KEY when that is not set).

Revision ID: b7d2e5f81a34
Revises: a1f4c7d20e93
Create Date: 2026-12-17 10:00:00
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from packages.security.encryption import decrypt_credential, encrypt_credential

revision: str = "b7d2e5f81a34"
down_revision: Union[str, None] = "a1f4c7d20e93"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLE = "integration_connections"
JSON_COLUMNS = ("connection_config", "oauth_token")
STRING_COLUMNS = ("api_key", "api_secret", "password", "webhook_secret")
ALL_COLUMNS = JSON_COLUMNS + STRING_COLUMNS + ("connection_string",)


def _convert(function) -> None:
    conn = op.get_bind()
    columns = ", ".join(ALL_COLUMNS)
    for row in conn.execute(sa.text(f"SELECT id, {columns} FROM {TABLE}")).mappings().all():  # nosec B608
        changed = {c: function(row[c]) for c in ALL_COLUMNS if row[c]}
        if changed:
            assignments = ", ".join(f"{c} = :{c}" for c in changed)
            conn.execute(
                sa.text(f"UPDATE {TABLE} SET {assignments} WHERE id = :row_id"),  # nosec B608
                {**changed, "row_id": row["id"]},
            )


def upgrade() -> None:
    for column in JSON_COLUMNS:
        op.alter_column(
            TABLE, column, type_=sa.Text(), existing_type=postgresql.JSON(), postgresql_using=f"{column}::text"
        )
    for column in STRING_COLUMNS:
        op.alter_column(TABLE, column, type_=sa.Text(), existing_type=sa.String(500))
    # decrypt first: a value that is already encrypted must not be encrypted twice
    _convert(lambda value: encrypt_credential(decrypt_credential(value)))


def downgrade() -> None:
    _convert(decrypt_credential)
    for column in STRING_COLUMNS:
        op.alter_column(TABLE, column, type_=sa.String(500), existing_type=sa.Text())
    for column in JSON_COLUMNS:
        op.alter_column(
            TABLE, column, type_=postgresql.JSON(), existing_type=sa.Text(), postgresql_using=f"{column}::json"
        )
