"""Helpers that let Celery run `async def` tasks, and give them a tenant database session."""

import asyncio
import functools
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator, Awaitable, Callable, List
from uuid import UUID

from celery import shared_task
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from packages.database.core import AsyncSessionLocal, async_engine
from packages.database.models import Organization
from packages.database.tenant_context import set_tenant_context


async def _run_and_release(coroutine: Awaitable[Any]) -> Any:
    try:
        return await coroutine
    finally:
        # Pooled connections belong to this event loop and must not outlive it
        await async_engine.dispose()


def async_task(**options: Any) -> Callable[[Callable[..., Awaitable[Any]]], Any]:
    """
    `shared_task` for coroutine functions.

    Celery itself would call the function, never await it, and report success. In a worker
    the coroutine runs to completion on a fresh event loop. When a loop is already running
    (tests), calling the task returns the coroutine for the caller to await.
    """

    def decorator(function: Callable[..., Awaitable[Any]]) -> Any:
        @functools.wraps(function)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            coroutine = function(*args, **kwargs)
            try:
                asyncio.get_running_loop()
            except RuntimeError:
                return asyncio.run(_run_and_release(coroutine))
            return coroutine

        return shared_task(**options)(wrapper)

    return decorator


@asynccontextmanager
async def tenant_session(organization_id: Any) -> AsyncIterator[AsyncSession]:
    """Database session limited to one tenant by Row-Level Security."""
    async with AsyncSessionLocal() as session:
        await set_tenant_context(session, UUID(str(organization_id)))
        yield session


async def all_organization_ids() -> List[UUID]:
    """Ids of all organizations, for maintenance that visits every tenant in turn."""
    async with AsyncSessionLocal() as session:
        return list((await session.execute(select(Organization.id).order_by(Organization.id))).scalars())
