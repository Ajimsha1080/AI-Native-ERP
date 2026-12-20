"""Tests for Item 11: DB connection/transaction is released before waiting for AI model calls."""

from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest

from apps.api.v1.routes.knowledge import _answer
from packages.auth.dependencies import UserTokenPayload
from packages.billing.usage import LLMUsage
from packages.rag.pipeline import RAGResponse


@pytest.mark.asyncio
async def test_knowledge_answer_releases_db_transaction_before_llm_call():
    org_id = uuid4()
    user_id = uuid4()
    user = UserTokenPayload(
        user_id=user_id, org_id=org_id, email="mgr@test.com", role="manager", department="global"
    )
    events = []

    fake_db = MagicMock()

    async def fake_commit():
        events.append("db_commit")

    fake_db.commit = AsyncMock(side_effect=fake_commit)

    fake_engine = MagicMock()

    def fake_answer_question(**kwargs):
        events.append("llm_call")
        return RAGResponse(
            question="What is policy?",
            answer="Test answer",
            citations=[],
            intent={"type": "qa"},
            rewritten_queries=[],
            grounding={},
            pipeline_stages=[],
            retrieved_chunks_count=0,
        )

    fake_engine.answer_question = fake_answer_question

    with patch("apps.api.v1.routes.knowledge.PlanLimitEnforcer.reserve_tokens", new=AsyncMock(return_value=uuid4())), \
         patch("apps.api.v1.routes.knowledge.tenant_index.engine_for", new=AsyncMock(return_value=fake_engine)), \
         patch("packages.billing.usage.finalize_reservation", new=AsyncMock()):
        res = await _answer(fake_db, user, "What is policy?", "global", 5, LLMUsage())

    assert res.answer == "Test answer"
    assert events == ["db_commit", "llm_call"], f"Expected DB commit before LLM call, got {events}"
