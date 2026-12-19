"""
Health task: checks the database, Redis, the task queue, this machine's resources and, when
they are configured, the AI provider and Stripe.

The result is logged; anything that is not healthy is logged as a warning or an error, which
is what log-based alerts should watch.
"""

import asyncio
import logging
import time
from typing import Any, Dict, List

import httpx
import psutil
import redis
from sqlalchemy import text

from apps.worker.runtime import async_task
from packages.config import get_settings
from packages.database.core import AsyncSessionLocal

logger = logging.getLogger("worker.health")
settings = get_settings()

QUEUE_WARNING_DEPTH = 1000
WARNING_PERCENT = 80
CRITICAL_PERCENT = 90


async def _check_database() -> Dict[str, Any]:
    started = time.perf_counter()
    async with AsyncSessionLocal() as session:
        await session.execute(text("SELECT 1"))
    elapsed = round(time.perf_counter() - started, 4)
    return {"status": "healthy" if elapsed < 2 else "warning", "response_time": elapsed}


def _check_redis() -> Dict[str, Any]:
    client = redis.from_url(settings.redis_url, socket_connect_timeout=2, socket_timeout=2)
    try:
        started = time.perf_counter()
        client.ping()
        elapsed = round(time.perf_counter() - started, 4)
        depth = client.llen("celery")
    finally:
        client.close()
    return {
        "status": "healthy" if depth < QUEUE_WARNING_DEPTH else "warning",
        "response_time": elapsed,
        "queue_depth": depth,
    }


def _check_resources() -> Dict[str, Any]:
    usage = {
        "cpu": psutil.cpu_percent(interval=0.5),
        "memory": psutil.virtual_memory().percent,
        "disk": psutil.disk_usage(".").percent,
    }
    worst = max(usage.values())
    status = "critical" if worst > CRITICAL_PERCENT else "warning" if worst > WARNING_PERCENT else "healthy"
    return {"status": status, "percent_used": usage}


def _provider_requests() -> Dict[str, Dict[str, Any]]:
    """Free, read-only requests that succeed when a configured provider accepts our key."""
    providers: Dict[str, Dict[str, Any]] = {}
    if settings.openai_api_key:
        providers["openai"] = {
            "url": "https://api.openai.com/v1/models",
            "headers": {"Authorization": f"Bearer {settings.openai_api_key}"},
        }
    if settings.anthropic_api_key:
        providers["anthropic"] = {
            "url": "https://api.anthropic.com/v1/models",
            "headers": {"x-api-key": settings.anthropic_api_key, "anthropic-version": "2023-06-01"},
        }
    if settings.stripe_secret_key:
        providers["stripe"] = {"url": "https://api.stripe.com/v1/balance", "auth": (settings.stripe_secret_key, "")}
    return providers


async def _check_provider(request: Dict[str, Any]) -> Dict[str, Any]:
    """An unreachable provider degrades the service, but the ERP itself keeps working."""
    try:
        async with httpx.AsyncClient(timeout=5) as client:
            response = await client.get(**request)
    except httpx.HTTPError as exc:
        return {"status": "warning", "error": type(exc).__name__}
    if response.status_code == 200:
        return {"status": "healthy"}
    return {"status": "warning", "error": f"HTTP {response.status_code}"}


@async_task(bind=True, name="health.check_system_health")
async def check_system_health_task(self) -> Dict[str, Any]:
    """Run all checks. One failing check does not stop the others."""
    checks: Dict[str, Dict[str, Any]] = {}
    for name, check in (
        ("database", _check_database()),
        ("redis", asyncio.to_thread(_check_redis)),
        ("resources", asyncio.to_thread(_check_resources)),
        *((name, _check_provider(request)) for name, request in _provider_requests().items()),
    ):
        try:
            checks[name] = await check
        except Exception as exc:
            logger.exception("Health check '%s' failed", name)
            checks[name] = {"status": "critical", "error": type(exc).__name__}

    issues: List[str] = [f"{name}: {result['status']}" for name, result in checks.items() if result["status"] != "healthy"]
    statuses = {result["status"] for result in checks.values()}
    overall = "unhealthy" if "critical" in statuses else "degraded" if "warning" in statuses else "healthy"
    level = {"healthy": logging.INFO, "degraded": logging.WARNING, "unhealthy": logging.ERROR}[overall]
    logger.log(level, "System health: %s %s", overall, "; ".join(issues))
    return {"status": overall, "checks": checks, "issues": issues}
