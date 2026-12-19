"""
Tenant context management for PostgreSQL Row-Level Security.

Every database session used by an authenticated route sets the
PostgreSQL session-level variable `app.tenant_id`, which RLS policies
read via `current_setting('app.tenant_id')::uuid`.
"""

from typing import AsyncGenerator, Annotated, Optional
from uuid import UUID

from fastapi import Depends
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from packages.database.core import AsyncSessionLocal
from packages.auth.dependencies import get_current_user, get_optional_current_user, UserTokenPayload


import structlog

logger = structlog.get_logger(__name__)


async def set_tenant_context(session: AsyncSession, org_id: UUID) -> None:
    """Set PostgreSQL session-level tenant context for RLS."""
    session.info["tenant_id"] = str(org_id)

    bind = getattr(session, "bind", None)
    if bind is not None and hasattr(bind, "dialect"):
        dialect_name = bind.dialect.name.lower()
    else:
        conn = await session.connection()
        dialect_name = conn.dialect.name.lower()

    # SQLite does not support PostgreSQL set_config / RLS session variables
    if dialect_name == "sqlite":
        return

    try:
        await session.execute(
            text(
                "SELECT set_config('app.tenant_id', :org_id, true), "
                "set_config('app.auth_email', '', true), set_config('app.auth_user_id', '', true)"
            ),
            {"org_id": str(org_id)},
        )
    except Exception as e:
        logger.error(
            "tenant_context.set_failed",
            organization_id=str(org_id),
            dialect=dialect_name,
            error=str(e),
        )
        try:
            import sentry_sdk
            sentry_sdk.capture_exception(e)
        except Exception:
            pass

        raise RuntimeError(
            f"Failed to set PostgreSQL tenant isolation context for organization '{org_id}': {e}"
        ) from e


async def set_auth_lookup(
    session: AsyncSession, *, email: Optional[str] = None, user_id: Optional[UUID] = None
) -> None:
    """
    Allow this transaction to read the single user row with the given email or id.

    For authentication only, before the tenant is known. Call set_tenant_context() with
    the user's organization as soon as it has been loaded; that clears this lookup.
    """
    conn = await session.connection()
    if conn.dialect.name == "sqlite":
        return
    await session.execute(
        text(
            "SELECT set_config('app.auth_email', :email, true), "
            "set_config('app.auth_user_id', :user_id, true)"
        ),
        {"email": email or "", "user_id": str(user_id) if user_id else ""},
    )


async def get_tenant_db(
    current_user: Annotated[UserTokenPayload, Depends(get_current_user)],
) -> AsyncGenerator[AsyncSession, None]:
    """Yield an AsyncSession with tenant context configured."""
    async with AsyncSessionLocal() as session:
        await set_tenant_context(session, current_user.org_id)
        try:
            yield session
        except Exception:
            await session.rollback()
            raise
        finally:
            await session.close()


async def get_raw_db() -> AsyncGenerator[AsyncSession, None]:
    """Yield a raw AsyncSession without tenant context (for unauthenticated auth routes)."""
    async with AsyncSessionLocal() as session:
        try:
            yield session
        except Exception:
            await session.rollback()
            raise
        finally:
            await session.close()


TenantDB = Annotated[AsyncSession, Depends(get_tenant_db)]
RawDB = Annotated[AsyncSession, Depends(get_raw_db)]


async def get_optional_tenant_db(
    current_user: Annotated[Optional[UserTokenPayload], Depends(get_optional_current_user)],
) -> AsyncGenerator[Optional[AsyncSession], None]:
    """Yield an AsyncSession with tenant context if authenticated, or None if unauthenticated."""
    if not current_user:
        yield None
        return
    async with AsyncSessionLocal() as session:
        await set_tenant_context(session, current_user.org_id)
        try:
            yield session
        except Exception:
            await session.rollback()
            raise
        finally:
            await session.close()


OptionalTenantDB = Annotated[Optional[AsyncSession], Depends(get_optional_tenant_db)]

