"""
LLM usage accounting.

`track_llm_usage()` collects the real token counts and cost of every model call made inside
the block, including calls made in threads started with `asyncio.to_thread`. Callers store
the total with `record_agent_run()`; the daily plan budget is the sum of those rows.
"""

import logging
import threading
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
from typing import Any, Iterator, Optional
from uuid import UUID

import structlog
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from packages.database.models.erp.agent_runs import AgentRun

logger = logging.getLogger("billing.usage")
struct_logger = structlog.get_logger("billing.usage")


class LLMUsage:
    """Running total for one request."""

    def __init__(self) -> None:
        self.input_tokens = 0
        self.output_tokens = 0
        self.cost_usd = 0.0
        self.calls = 0
        self._lock = threading.Lock()

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens

    def add(self, input_tokens: int, output_tokens: int, cost_usd: float = 0.0) -> None:
        with self._lock:
            self.input_tokens += input_tokens
            self.output_tokens += output_tokens
            self.cost_usd += cost_usd
            self.calls += 1


_current: ContextVar[Optional[LLMUsage]] = ContextVar("llm_usage", default=None)


@contextmanager
def track_llm_usage() -> Iterator[LLMUsage]:
    """Collect usage of all model calls in this block. A nested block also counts in the outer one."""
    outer = _current.get()
    usage = LLMUsage()
    token = _current.set(usage)
    try:
        yield usage
    finally:
        _current.reset(token)
        if outer is not None and usage.calls:
            outer.add(usage.input_tokens, usage.output_tokens, usage.cost_usd)


def add_llm_response(response: Any) -> None:
    """Add the usage reported by a model response to the active block, if there is one."""
    usage = _current.get()
    reported = getattr(response, "usage", None)
    if usage is None or reported is None:
        return
    try:
        input_tokens = int(getattr(reported, "prompt_tokens", 0) or 0)
        output_tokens = int(getattr(reported, "completion_tokens", 0) or 0)
    except (TypeError, ValueError):
        return
    cost = 0.0
    try:
        import litellm

        cost = float(litellm.completion_cost(completion_response=response) or 0.0)
    except Exception:
        # The price of this model is unknown; tokens are still counted.
        logger.debug("No price known for model response", exc_info=True)
    usage.add(input_tokens, output_tokens, cost)


RESERVATION_TTL_MINUTES = 10


async def tokens_used_today(session: AsyncSession, organization_id: UUID) -> int:
    """Tokens consumed or actively reserved by the organization since midnight UTC.

    Abandoned reservations older than `RESERVATION_TTL_MINUTES` are excluded.
    """
    from datetime import timedelta
    from sqlalchemy import and_, or_

    now_naive = datetime.now(timezone.utc).replace(tzinfo=None)
    midnight = now_naive.replace(hour=0, minute=0, second=0, microsecond=0)
    res_cutoff = now_naive - timedelta(minutes=RESERVATION_TTL_MINUTES)
    result = await session.execute(
        select(func.coalesce(func.sum(AgentRun.token_input + AgentRun.token_output), 0)).where(
            AgentRun.organization_id == organization_id,
            AgentRun.created_at >= midnight,
            or_(
                AgentRun.status != "reserved",
                AgentRun.created_at >= res_cutoff,
            ),
            and_(AgentRun.status != "expired"),
        )
    )
    return int(result.scalar() or 0)


async def finalize_reservation(
    organization_id: UUID,
    reservation_id: UUID,
    usage: LLMUsage,
    prompt: Optional[str] = None,
    response: Optional[str] = None,
    latency_ms: int = 0,
    status: str = "completed",
    session_id: Optional[str] = None,
) -> None:
    """Replace a reserved token estimate with the actual LLM usage (never expires once finalized)."""
    from packages.database.core import AsyncSessionLocal
    from packages.database.tenant_context import set_tenant_context

    async with AsyncSessionLocal() as session:
        await set_tenant_context(session, organization_id)
        run = await session.get(AgentRun, reservation_id)
        if run is not None and run.organization_id == organization_id:
            run.token_input = usage.input_tokens
            run.token_output = usage.output_tokens
            run.cost_usd = usage.cost_usd
            run.latency_ms = latency_ms
            run.status = status
            if prompt is not None:
                run.prompt = prompt
            if response is not None:
                run.response = response
            if session_id is not None:
                run.session_id = session_id
            await session.commit()


async def record_agent_run(
    organization_id: UUID,
    user_id: Optional[UUID],
    graph_name: str,
    prompt: str,
    response: Optional[str],
    usage: LLMUsage,
    latency_ms: int,
    status: str = "completed",
    session_id: Optional[str] = None,
) -> None:
    """
    Store one AI run in its own transaction, so it is kept even when the request fails.

    A failure to record is logged as an error but does not discard an answer the customer
    has already been charged for by the model provider.
    """
    from packages.database.core import AsyncSessionLocal
    from packages.database.tenant_context import set_tenant_context

    try:
        async with AsyncSessionLocal() as session:
            await set_tenant_context(session, organization_id)
            session.add(
                AgentRun(
                    organization_id=organization_id,
                    user_id=user_id,
                    graph_name=graph_name,
                    prompt=prompt,
                    status=status,
                    response=response,
                    token_input=usage.input_tokens,
                    token_output=usage.output_tokens,
                    cost_usd=usage.cost_usd,
                    latency_ms=latency_ms,
                    session_id=session_id,
                )
            )
            await session.commit()
        if usage.cost_usd and usage.cost_usd > 0:
            # Matches CloudWatch metric filter pattern: { $.cost_usd > 0 }
            struct_logger.info(
                "ai.usage.recorded",
                organization_id=str(organization_id),
                graph_name=graph_name,
                token_input=usage.input_tokens,
                token_output=usage.output_tokens,
                cost_usd=float(usage.cost_usd),
                latency_ms=latency_ms,
            )
    except Exception:
        logger.exception("Could not record AI usage for organization %s", organization_id)
