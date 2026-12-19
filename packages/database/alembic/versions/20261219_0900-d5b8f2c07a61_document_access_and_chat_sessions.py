"""Store the department of documents, and the conversation of chat runs.

The department that may read a document was only written into its chunks. Copy it to
documents.access_level, which lists and searches now check; otherwise documents that were
limited to a department would appear as readable by everyone.

Revision ID: d5b8f2c07a61
Revises: c3e9a6b41f57
Create Date: 2026-12-19 09:00:00
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "d5b8f2c07a61"
down_revision: Union[str, None] = "c3e9a6b41f57"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # On a new database the first migration has built the tables from the current models
    inspector = sa.inspect(op.get_bind())
    if "session_id" not in {c["name"] for c in inspector.get_columns("agent_runs")}:
        op.add_column("agent_runs", sa.Column("session_id", sa.String(length=100), nullable=True))
    if "ix_agent_run_conversation" not in {i["name"] for i in inspector.get_indexes("agent_runs")}:
        op.create_index("ix_agent_run_conversation", "agent_runs", ["user_id", "session_id", "created_at"])
    if op.get_bind().dialect.name != "postgresql":
        return
    # The tables force Row-Level Security on their owner too, which would hide every row here
    tables = ("documents", "knowledge_documents", "knowledge_chunks")
    for table in tables:
        op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY")
    op.execute(
        """
        UPDATE documents d SET access_level = lower(c.department)
        FROM (
            SELECT document_id, min(left(metadata->>'department', 50)) AS department
            FROM knowledge_chunks
            WHERE metadata->>'department' IS NOT NULL
            GROUP BY document_id
        ) c
        WHERE c.document_id = d.id AND (d.access_level IS NULL OR d.access_level = '')
        """
    )
    for table in tables:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")


def downgrade() -> None:
    op.drop_index("ix_agent_run_conversation", table_name="agent_runs")
    op.drop_column("agent_runs", "session_id")
