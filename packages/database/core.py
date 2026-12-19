"""
Database core functionality - Enterprise Edition.

Provides enterprise-grade PostgreSQL connection pooling, async session management,
Row-Level Security (RLS) multi-tenant policies, native pgvector extension setup,
and health diagnostics.
"""

from contextlib import contextmanager, asynccontextmanager
from typing import Any, AsyncGenerator, Dict, Generator, List, Optional
import time
import os
import sys
import logging
from sqlalchemy import create_engine, text, event
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine, async_sessionmaker
from sqlalchemy.orm import sessionmaker, Session

logger = logging.getLogger("database.core")

# Add parent directory to path for imports
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from dotenv import load_dotenv
load_dotenv()

# Database URL configuration and fail-fast startup guard
ENVIRONMENT = os.getenv("ENVIRONMENT", "development").strip().lower()
RAW_DATABASE_URL = os.getenv("DATABASE_URL", "").strip()

if not RAW_DATABASE_URL:
    if ENVIRONMENT not in ("test", "testing"):
        raise RuntimeError(
            f"FATAL DATABASE CONFIGURATION: 'DATABASE_URL' environment variable is missing or empty in '{ENVIRONMENT}' environment! "
            "A PostgreSQL database connection string is required in all non-test environments to ensure connection pooling and Row-Level Security (RLS) multi-tenant isolation."
        )
    DATABASE_URL = "sqlite:///./test.db"
else:
    DATABASE_URL = RAW_DATABASE_URL

if ENVIRONMENT in ("production", "prod") and "sqlite" in DATABASE_URL.lower():
    raise RuntimeError(
        "FATAL DATABASE CONFIGURATION: SQLite is forbidden in production environment! "
        "A PostgreSQL database is required for connection pooling and Row-Level Security (RLS)."
    )

# Derive Async & Sync Database URLs
if DATABASE_URL.startswith("sqlite:///"):
    ASYNC_DATABASE_URL = DATABASE_URL.replace("sqlite:///", "sqlite+aiosqlite:///")
    SYNC_DATABASE_URL = DATABASE_URL
elif DATABASE_URL.startswith("postgresql+asyncpg://"):
    ASYNC_DATABASE_URL = DATABASE_URL
    SYNC_DATABASE_URL = DATABASE_URL.replace("postgresql+asyncpg://", "postgresql+psycopg2://")
elif DATABASE_URL.startswith("postgresql://"):
    ASYNC_DATABASE_URL = DATABASE_URL.replace("postgresql://", "postgresql+asyncpg://")
    SYNC_DATABASE_URL = DATABASE_URL.replace("postgresql://", "postgresql+psycopg2://")
elif DATABASE_URL.startswith("postgres://"):
    ASYNC_DATABASE_URL = DATABASE_URL.replace("postgres://", "postgresql+asyncpg://")
    SYNC_DATABASE_URL = DATABASE_URL.replace("postgres://", "postgresql+psycopg2://")
else:
    ASYNC_DATABASE_URL = DATABASE_URL
    SYNC_DATABASE_URL = DATABASE_URL

is_sqlite = "sqlite" in DATABASE_URL
is_dev = os.getenv("ENVIRONMENT", "development") == "development"

# Configure Enterprise-Grade Engine Options
if is_sqlite:
    async_engine_kwargs = {
        "echo": False,
    }
    sync_engine_kwargs = {
        "echo": False,
        "connect_args": {"check_same_thread": False},
    }
else:
    # Enterprise High-Concurrency PostgreSQL Configuration
    async_engine_kwargs = {
        "echo": is_dev,
        "pool_size": int(os.getenv("DB_POOL_SIZE", "20")),
        "max_overflow": int(os.getenv("DB_MAX_OVERFLOW", "30")),
        "pool_pre_ping": True,
        "pool_recycle": 1800,  # Recycle every 30 mins to avoid stale connection drops
        "pool_timeout": 30,    # Max seconds to wait for a connection from pool
        "connect_args": {
            "server_settings": {
                "application_name": "agentic_erp_api",
                "timezone": "UTC",
                "statement_timeout": "60000",  # 60 second query timeout to prevent table lock deadlocks
            }
        }
    }
    sync_engine_kwargs = {
        "echo": is_dev,
        "pool_size": int(os.getenv("DB_POOL_SIZE", "10")),
        "max_overflow": int(os.getenv("DB_MAX_OVERFLOW", "20")),
        "pool_pre_ping": True,
        "pool_recycle": 1800,
        "pool_timeout": 30,
        "connect_args": {
            "application_name": "agentic_erp_worker",
        }
    }

# Create async engine
async_engine = create_async_engine(
    ASYNC_DATABASE_URL,
    **async_engine_kwargs
)

# Create async session factory
AsyncSessionLocal = async_sessionmaker(
    async_engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autocommit=False,
    autoflush=False,
)

# Create sync engine for worker/background tasks
engine = create_engine(
    SYNC_DATABASE_URL,
    **sync_engine_kwargs
)

# Create session factory for sync
SessionLocal = sessionmaker(
    engine,
    class_=Session,
    expire_on_commit=False,
)


@event.listens_for(Session, "after_begin")
def reapply_tenant_context_on_begin(session, transaction, connection):
    """
    Ensures PostgreSQL session-level tenant isolation survives transaction commit() mid-request.
    When a transaction begins or restarts after commit(), re-applies app.tenant_id from session.info.
    """
    org_id = session.info.get("tenant_id")
    if org_id and connection.dialect.name != "sqlite":
        connection.execute(
            text("SELECT set_config('app.tenant_id', :org_id, true)"),
            {"org_id": str(org_id)}
        )


async def init_enterprise_extensions() -> None:
    """
    Ensures required enterprise PostgreSQL extensions are enabled:
    - vector: Native high-performance vector similarity search (pgvector)
    - uuid-ossp: Enterprise UUID generator functions
    - pg_trgm: Trigram fuzzy text matching index accelerator
    - btree_gin: Multi-column composite GIN indexes
    """
    if is_sqlite:
        return

    extensions = ["vector", "uuid-ossp", "pg_trgm", "btree_gin"]
    async with async_engine.begin() as conn:
        for ext in extensions:
            try:
                await conn.execute(text(f'CREATE EXTENSION IF NOT EXISTS "{ext}";'))
                logger.info(f"PostgreSQL extension '{ext}' verified active.")
            except Exception as e:
                logger.debug(f"Extension '{ext}' init note: {e}")


async def check_db_health() -> Dict[str, Any]:
    """
    Enterprise health check measuring round-trip latency and pool metrics.
    """
    start = time.time()
    try:
        async with AsyncSessionLocal() as session:
            res = await session.execute(text("SELECT 1"))
            res.scalar()
        latency_ms = round((time.time() - start) * 1000, 2)
        return {
            "status": "healthy",
            "latency_ms": latency_ms,
            "dialect": "postgresql" if not is_sqlite else "sqlite",
            "pool_size": async_engine.pool.size() if hasattr(async_engine, "pool") else 0,
            "checked_in": async_engine.pool.checkedin() if hasattr(async_engine, "pool") else 0,
            "checked_out": async_engine.pool.checkedout() if hasattr(async_engine, "pool") else 0,
        }
    except Exception as e:
        latency_ms = round((time.time() - start) * 1000, 2)
        return {
            "status": "unhealthy",
            "latency_ms": latency_ms,
            "error": str(e),
            "dialect": "postgresql" if not is_sqlite else "sqlite",
        }


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    """
    Get database session for async operations (FastAPI dependency).
    """
    async with AsyncSessionLocal() as session:
        try:
            yield session
        finally:
            await session.close()


async def get_async_db_session() -> AsyncGenerator[AsyncSession, None]:
    """
    Get async database session generator (for worker tasks and services).
    """
    async with AsyncSessionLocal() as session:
        try:
            yield session
        finally:
            await session.close()


def get_sync_db() -> Generator[Session, None, None]:
    """
    Get database session for sync operations.
    """
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


def get_engine():
    """Get the async database engine."""
    return async_engine


async def create_db_and_tables() -> None:
    """
    Create database and all tables from Base metadata, then initialize enterprise extensions.
    """
    from .models.base import Base
    await init_enterprise_extensions()
    async with async_engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    await create_rls_policies()


async def drop_all_tables() -> None:
    """
    Drop all tables.
    """
    from .models.base import Base
    async with async_engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)


def init_database() -> None:
    """
    Initialize database with all tables synchronously.
    """
    from .models.base import Base
    Base.metadata.create_all(bind=engine)


def reset_database() -> None:
    """
    Reset database - drop all tables and recreate.
    """
    from .models.base import Base
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)


def get_rls_tables() -> List[str]:
    """
    Dynamically discover all metadata tables that have an organization_id column
    (excluding the top-level 'organizations' entity itself).
    """
    from .models.base import Base
    import packages.database.models  # Ensure all model tables are registered in metadata
    rls_tables = set()
    for table_name, table in Base.metadata.tables.items():
        if "organization_id" in table.columns and table_name != "organizations":
            rls_tables.add(table_name)
    return sorted(list(rls_tables))


# Tenant tables without an organization_id: (foreign key column, parent table). A row is
# visible when its parent is, which the parent's own policy decides.
CHILD_TABLE_PARENTS = {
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


def child_policy_statements() -> List[str]:
    """Policies for CHILD_TABLE_PARENTS."""
    statements = []
    for table, (column, parent) in CHILD_TABLE_PARENTS.items():
        visible = f"EXISTS (SELECT 1 FROM {parent} p WHERE p.id = {table}.{column})"  # nosec B608
        statements += [
            f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;",
            f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY;",
            f"DROP POLICY IF EXISTS tenant_isolation ON {table};",
            f"CREATE POLICY tenant_isolation ON {table} FOR ALL USING ({visible}) WITH CHECK ({visible});",
        ]
    return statements


def auth_lookup_policy_statements() -> List[str]:
    """
    Policies that let authentication find one account before its tenant is known.

    Login starts with only an email, and token refresh with only a user id, so the
    tenant_isolation policy would hide every row. These SELECT-only policies expose
    just the row matching the identity named in app.auth_email / app.auth_user_id.
    Both settings are transaction-local and only set by set_auth_lookup().
    """
    return [
        'DROP POLICY IF EXISTS auth_lookup ON users;',
        "CREATE POLICY auth_lookup ON users FOR SELECT USING ("
        "lower(email) = lower(NULLIF(current_setting('app.auth_email', true), '')) "
        "OR id = NULLIF(current_setting('app.auth_user_id', true), '')::uuid);",
    ]


async def create_rls_policies(target_engine: Any = None) -> None:
    """
    Enable PostgreSQL Row-Level Security on all tenant-scoped tables.

    Creates a tenant_isolation policy with explicit USING and WITH CHECK clauses:
    - USING: restricts SELECT, UPDATE, DELETE queries to rows matching app.tenant_id
    - WITH CHECK: restricts INSERT and UPDATE writes to rows matching app.tenant_id

    Only the owner of the tables may do this; pass its engine as target_engine when the
    application itself connects as the restricted role.
    """
    if is_sqlite:
        return

    tables = get_rls_tables()
    async with (target_engine or async_engine).begin() as conn:
        for statement in auth_lookup_policy_statements() + child_policy_statements():
            await conn.execute(text(statement))
        for table in tables:
            try:
                # Enable and Force RLS on the table (enforces isolation for the table owner too;
                # superusers and BYPASSRLS roles are never restricted by PostgreSQL)
                await conn.execute(
                    text(f"ALTER TABLE IF EXISTS {table} ENABLE ROW LEVEL SECURITY;")
                )
                await conn.execute(
                    text(f"ALTER TABLE IF EXISTS {table} FORCE ROW LEVEL SECURITY;")
                )
                # Drop existing policy so setup is idempotent
                await conn.execute(
                    text(f"DROP POLICY IF EXISTS tenant_isolation ON {table};")
                )
                # Create defensive read & write policy with both USING and WITH CHECK
                await conn.execute(
                    text(
                        f"CREATE POLICY tenant_isolation ON {table} "
                        f"FOR ALL "
                        f"USING (organization_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid) "
                        f"WITH CHECK (organization_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid);"
                    )
                )
            except Exception as e:
                logger.error(f"RLS policy setup failed on {table}: {e}")
                raise


async def assert_rls_policies_active() -> None:
    """
    Startup assertion / health check that verifies every table with an organization_id column
    has an active Row-Level Security tenant_isolation policy.
    Fails fast (raises RuntimeError, refusing to serve traffic) if any table lacks protection.
    """
    if is_sqlite:
        return

    async with async_engine.begin() as conn:
        # 1. Query information_schema for all existing public tables containing an organization_id column
        schema_res = await conn.execute(
            text(
                "SELECT DISTINCT table_name FROM information_schema.columns "
                "WHERE table_schema = 'public' AND column_name = 'organization_id' "
                "AND table_name != 'organizations';"
            )
        )
        required_tables = {row[0] for row in schema_res.fetchall()} | set(CHILD_TABLE_PARENTS)

        # 2. Tables whose PERMISSIVE tenant_isolation policy exists and where RLS is enabled and
        #    forced. A RESTRICTIVE policy on its own grants nothing, so it does not count.
        res = await conn.execute(
            text(
                "SELECT p.tablename FROM pg_policies p "
                "JOIN pg_class c ON c.relname = p.tablename "
                "JOIN pg_namespace n ON n.oid = c.relnamespace AND n.nspname = p.schemaname "
                "WHERE p.schemaname = 'public' AND p.policyname = 'tenant_isolation' "
                "AND p.permissive = 'PERMISSIVE' AND c.relrowsecurity AND c.relforcerowsecurity;"
            )
        )
        active_tables = {row[0] for row in res.fetchall()}

        # 3. A role that bypasses RLS makes every policy meaningless.
        bypasses = (
            await conn.execute(
                text("SELECT rolsuper OR rolbypassrls FROM pg_roles WHERE rolname = current_user;")
            )
        ).scalar()
        if bypasses:
            message = (
                "The database role used by the application bypasses Row-Level Security. "
                "Connect as the restricted 'app_user' role."
            )
            if ENVIRONMENT in ("production", "prod", "staging"):
                raise RuntimeError(f"STOP-SHIP RLS SECURITY FAILURE: {message}")
            logger.warning(message)

        missing = required_tables - active_tables
        if missing:
            raise RuntimeError(
                f"STOP-SHIP RLS SECURITY FAILURE: The following tables have an 'organization_id' "
                f"column but lack an active tenant_isolation policy: {sorted(list(missing))}. "
                f"Refusing to serve traffic."
            )
        logger.info(f"RLS verification passed: All {len(required_tables)} tenant tables protected by tenant_isolation policy.")



@contextmanager
def session_scope() -> Generator[Session, None, None]:
    """
    Provide a transactional scope around a series of operations.
    """
    session = SessionLocal()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


@asynccontextmanager
async def async_session_scope() -> AsyncGenerator[AsyncSession, None]:
    """
    Provide a transactional scope for async operations.
    """
    async with AsyncSessionLocal() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise
        finally:
            await session.close()
