from datetime import datetime, timezone
from decimal import Decimal
from uuid import UUID

import pytest

from polaris.db.enums import LLMProvider
from polaris.llm import LLMUsageRecord


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _kwargs(**overrides):
    base = {
        "timestamp": _now(),
        "function_role": "orchestrator",
        "provider": LLMProvider.anthropic,
        "model": "claude-sonnet-4-6",
        "input_tokens": 100,
        "output_tokens": 50,
        "latency_ms": 200,
        "cost_estimate": Decimal("0.001050"),
    }
    base.update(overrides)
    return base


def test_valid_construction():
    rec = LLMUsageRecord(**_kwargs())
    assert rec.function_role == "orchestrator"
    assert rec.provider == LLMProvider.anthropic
    assert rec.error is None


def test_function_role_not_empty():
    with pytest.raises(ValueError, match="function_role"):
        LLMUsageRecord(**_kwargs(function_role=""))


def test_model_not_empty():
    with pytest.raises(ValueError, match="model"):
        LLMUsageRecord(**_kwargs(model=""))


def test_negative_input_tokens_raises():
    with pytest.raises(ValueError, match="input_tokens"):
        LLMUsageRecord(**_kwargs(input_tokens=-1))


def test_negative_output_tokens_raises():
    with pytest.raises(ValueError, match="output_tokens"):
        LLMUsageRecord(**_kwargs(output_tokens=-1))


def test_negative_latency_raises():
    with pytest.raises(ValueError, match="latency_ms"):
        LLMUsageRecord(**_kwargs(latency_ms=-1))


def test_negative_cost_raises():
    with pytest.raises(ValueError, match="cost_estimate"):
        LLMUsageRecord(**_kwargs(cost_estimate=Decimal("-0.01")))


def test_id_default_is_uuid():
    rec = LLMUsageRecord(**_kwargs())
    UUID(rec.id)


def test_error_optional_default_none():
    rec = LLMUsageRecord(**_kwargs())
    assert rec.error is None
