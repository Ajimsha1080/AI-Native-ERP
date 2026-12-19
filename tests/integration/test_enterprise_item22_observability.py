"""Tests for Item 22: structlog in API/worker, AI cost log matching CloudWatch filter, optional OTel."""

from unittest.mock import patch
from uuid import uuid4

import pytest

from packages.billing.usage import LLMUsage, record_agent_run
from packages.observability.otel import configure_otel
from tests.conftest import member_token


def test_configure_otel_noop_without_env():
    with patch.dict("os.environ", {"OTEL_EXPORTER_OTLP_ENDPOINT": ""}):
        assert configure_otel("test-svc") is False


@pytest.mark.asyncio
async def test_record_agent_run_logs_cost_usd_for_cloudwatch():
    org_id = uuid4()
    user_id = uuid4()
    await member_token(user_id, org_id, "viewer")
    usage = LLMUsage()
    usage.add(100, 50, 0.42)

    with patch("packages.billing.usage.struct_logger.info") as mock_info:
        await record_agent_run(org_id, user_id, "erp_supervisor", "test", "ok", usage, 120)
        mock_info.assert_called_once()
        _, kwargs = mock_info.call_args
        assert kwargs["cost_usd"] == 0.42
        assert kwargs["organization_id"] == str(org_id)
