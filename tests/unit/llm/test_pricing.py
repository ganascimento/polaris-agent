import dataclasses
import io
from decimal import Decimal

import pytest
from loguru import logger

from polaris.infra.db.enums import LLMProvider
from polaris.infra.llm.pricing import (
    PRICING_TABLE,
    ModelPrice,
    _warned_unknown,
    cost_estimate,
    is_known,
)


@pytest.fixture(autouse=True)
def _reset_warned_cache():
    _warned_unknown.clear()
    yield
    _warned_unknown.clear()


@pytest.fixture()
def warning_sink():
    buf = io.StringIO()
    sink_id = logger.add(buf, level="WARNING", format="{level}|{message}")
    try:
        yield buf
    finally:
        logger.remove(sink_id)


def test_pricing_table_covers_default_models():
    assert (LLMProvider.openai, "gpt-4o-mini") in PRICING_TABLE
    assert (LLMProvider.anthropic, "claude-sonnet-4-6") in PRICING_TABLE
    assert (LLMProvider.gemini, "gemini-2.5-flash") in PRICING_TABLE


def test_pricing_table_covers_heavy_models():
    assert (LLMProvider.openai, "gpt-4o") in PRICING_TABLE
    assert (LLMProvider.anthropic, "claude-opus-4-7") in PRICING_TABLE
    assert (LLMProvider.gemini, "gemini-2.5-pro") in PRICING_TABLE


def test_pricing_table_values_are_decimal_not_float():
    for k, v in PRICING_TABLE.items():
        assert isinstance(v, ModelPrice), k
        assert isinstance(v.price_in_per_1k, Decimal), k
        assert isinstance(v.price_out_per_1k, Decimal), k
        assert not isinstance(v.price_in_per_1k, float), k


def test_model_price_is_frozen():
    mp = next(iter(PRICING_TABLE.values()))
    with pytest.raises(dataclasses.FrozenInstanceError):
        mp.price_in_per_1k = Decimal("999")  # type: ignore[misc]


def test_cost_estimate_known_openai_mini():
    result = cost_estimate(LLMProvider.openai, "gpt-4o-mini", 1000, 500)
    assert result == Decimal("0.000450")


def test_cost_estimate_known_anthropic_sonnet():
    result = cost_estimate(LLMProvider.anthropic, "claude-sonnet-4-6", 1000, 1000)
    assert result == Decimal("0.018000")


def test_cost_estimate_known_gemini_flash():
    result = cost_estimate(LLMProvider.gemini, "gemini-2.5-flash", 2000, 1000)
    assert result == Decimal("0.003100")


def test_cost_estimate_zero_tokens_no_warning(warning_sink):
    result = cost_estimate(LLMProvider.openai, "gpt-4o-mini", 0, 0)
    assert result == Decimal("0.000000")
    assert "WARNING" not in warning_sink.getvalue()


def test_cost_estimate_unknown_returns_zero_and_warns(warning_sink):
    result = cost_estimate(LLMProvider.openai, "future-model", 1000, 1000)
    assert result == Decimal("0.000000")
    out = warning_sink.getvalue()
    assert "unknown LLM pricing" in out
    assert "future-model" in out


def test_cost_estimate_unknown_warning_only_once(warning_sink):
    cost_estimate(LLMProvider.openai, "future-model", 1000, 1000)
    cost_estimate(LLMProvider.openai, "future-model", 2000, 0)
    cost_estimate(LLMProvider.openai, "future-model", 0, 100)
    assert warning_sink.getvalue().count("unknown LLM pricing") == 1


def test_cost_estimate_unknown_per_model(warning_sink):
    cost_estimate(LLMProvider.openai, "future-1", 1, 1)
    cost_estimate(LLMProvider.openai, "future-1", 1, 1)
    cost_estimate(LLMProvider.openai, "future-2", 1, 1)
    cost_estimate(LLMProvider.openai, "future-2", 1, 1)
    assert warning_sink.getvalue().count("unknown LLM pricing") == 2


def test_cost_estimate_negative_input_tokens_raises():
    with pytest.raises(ValueError, match="non-negative"):
        cost_estimate(LLMProvider.openai, "gpt-4o-mini", -1, 0)


def test_cost_estimate_negative_output_tokens_raises():
    with pytest.raises(ValueError, match="non-negative"):
        cost_estimate(LLMProvider.openai, "gpt-4o-mini", 0, -1)


def test_cost_estimate_arithmetic_precision_six_decimal_places():
    result = cost_estimate(LLMProvider.openai, "gpt-4o-mini", 1234, 5678)
    assert result.as_tuple().exponent == -6


def test_cost_estimate_returns_decimal_not_float():
    result = cost_estimate(LLMProvider.openai, "gpt-4o-mini", 1000, 1000)
    assert isinstance(result, Decimal)
    assert not isinstance(result, float)


def test_is_known_true_for_known():
    assert is_known(LLMProvider.anthropic, "claude-sonnet-4-6") is True


def test_is_known_false_for_unknown_no_warning(warning_sink):
    assert is_known(LLMProvider.openai, "future") is False
    assert "WARNING" not in warning_sink.getvalue()
