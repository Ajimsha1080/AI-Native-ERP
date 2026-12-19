"""Replace RESTRICTIVE-only RLS policies with permissive tenant_isolation policies.

The base migration created only RESTRICTIVE policies. PostgreSQL grants access through
PERMISSIVE policies and uses RESTRICTIVE ones to narrow it, so with no permissive policy
the application role could not read or write a single tenant row, and the API refused to
start because it looks for a policy named "tenant_isolation".

Also adds the SELECT-only lookup policy that login and token refresh need on "users",
and sets the application role's password from APP_DB_PASSWORD when it is provided.

Revision ID: a1f4c7d20e93
Revises: 5262ff0c910a
Create Date: 2026-12-17 09:00:00
"""
import os
from typing import List, Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "a1f4c7d20e93"
down_revision: Union[str, None] = "5262ff0c910a"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TENANT_MATCH = "organization_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid"


def _tenant_tables(conn) -> List[str]:
    """Tables that exist in the database, rather than whatever the models define today."""
    rows = conn.execute(sa.text(
        "SELECT c.table_name FROM information_schema.columns c "
        "JOIN information_schema.tables t USING (table_schema, table_name) "
        "WHERE c.table_schema = 'public' AND t.table_type = 'BASE TABLE' "
        "AND c.column_name = 'organization_id' AND c.table_name <> 'organizations' "
        "ORDER BY c.table_name"
    ))
    return [row[0] for row in rows]


def upgrade() -> None:
    conn = op.get_bind()
    if conn.dialect.name != "postgresql":
        return

    for table in _tenant_tables(conn):
        op.execute(f'ALTER TABLE "{table}" ENABLE ROW LEVEL SECURITY')
        op.execute(f'ALTER TABLE "{table}" FORCE ROW LEVEL SECURITY')
        op.execute(f'DROP POLICY IF EXISTS "{table}_tenant_isolation" ON "{table}"')
        op.execute(f'DROP POLICY IF EXISTS tenant_isolation ON "{table}"')
        op.execute(
            f'CREATE POLICY tenant_isolation ON "{table}" AS PERMISSIVE FOR ALL '
            f"USING ({TENANT_MATCH}) WITH CHECK ({TENANT_MATCH})"
        )

    op.execute("DROP POLICY IF EXISTS auth_lookup ON users")
    op.execute(
        "CREATE POLICY auth_lookup ON users FOR SELECT USING ("
        "lower(email) = lower(NULLIF(current_setting('app.auth_email', true), '')) "
        "OR id = NULLIF(current_setting('app.auth_user_id', true), '')::uuid)"
    )

    # An email address must identify one account: login has nothing else to go on.
    duplicates = conn.execute(sa.text(
        "SELECT count(*) FROM (SELECT 1 FROM users GROUP BY lower(email) HAVING count(*) > 1) d"
    )).scalar_one()
    if duplicates:
        raise RuntimeError(
            f"{duplicates} email address(es) belong to more than one user account. "
            "Remove or rename the duplicates, then run this migration again."
        )
    op.execute("CREATE UNIQUE INDEX IF NOT EXISTS uix_user_email_lower ON users (lower(email))")

    # Migration history is not application data: the app role only needs to read it.
    op.execute("REVOKE INSERT, UPDATE, DELETE ON alembic_version FROM app_user")

    password = os.getenv("APP_DB_PASSWORD")
    if password:
        # ALTER ROLE takes no bind parameters, so PostgreSQL itself quotes the value.
        statement = conn.execute(
            sa.text("SELECT format('ALTER ROLE app_user WITH PASSWORD %L', CAST(:password AS text))"),
            {"password": password},
        ).scalar_one()
        conn.exec_driver_sql(statement.replace("%", "%%"))


def downgrade() -> None:
    conn = op.get_bind()
    if conn.dialect.name != "postgresql":
        return

    op.execute("DROP INDEX IF EXISTS uix_user_email_lower")
    op.execute("DROP POLICY IF EXISTS auth_lookup ON users")
    for table in _tenant_tables(conn):
        op.execute(f'DROP POLICY IF EXISTS tenant_isolation ON "{table}"')
        op.execute(
            f'CREATE POLICY "{table}_tenant_isolation" ON "{table}" AS RESTRICTIVE FOR ALL '
            f"USING ({TENANT_MATCH}) WITH CHECK ({TENANT_MATCH})"
        )
    op.execute("GRANT INSERT, UPDATE, DELETE ON alembic_version TO app_user")
