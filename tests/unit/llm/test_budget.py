import dataclasses
import io
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from langchain_core.outputs import Generation, LLMResult
from loguru import logger

from polaris.config import get_settings
from polaris.llm.budget import (
    BudgetExceededError,
    BudgetGate,
    BudgetGateCallbackHandler,
    BudgetSnapshot,
    _reset_for_tests,
    get_budget_gate,
)


@pytest.fixture(autouse=True)
def _reset_singleton():
    _reset_for_tests()
    yield
    _reset_for_tests()


@pytest.fixture(autouse=True)
def _clear_settings_cache():
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture()
def log_sink():
    buf = io.StringIO()
    sink_id = logger.add(buf, level="DEBUG", format="{level}|{message}")
    try:
        yield buf
    finally:
        logger.remove(sink_id)


def _set_loaded(
    gate: BudgetGate,
    spend: Decimal,
    *,
    month: date | None = None,
    loaded_at: datetime | None = None,
) -> None:
    gate._spend = spend
    gate._month = month or datetime.now(UTC).date().replace(day=1)
    gate._loaded_at = loaded_at or datetime.now(UTC)


def test_check_or_raise_no_op_when_budget_zero(monkeypatch, log_sink):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "fake")
    monkeypatch.setenv("LLM_API_KEY", "fake")
    monkeypatch.setenv("LLM_MONTHLY_BUDGET_USD", "0")
    get_settings.cache_clear()

    gate = BudgetGate()
    spy = MagicMock()
    gate._refresh_from_db = spy  # type: ignore[method-assign]
    gate.check_or_raise()
    spy.assert_not_called()


def test_check_or_raise_passes_when_under_budget(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "fake")
    monkeypatch.setenv("LLM_API_KEY", "fake")
    get_settings.cache_clear()

    gate = BudgetGate()
    _set_loaded(gate, Decimal("3"))
    gate.check_or_raise()


def test_check_or_raise_passes_when_exactly_at_budget(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "fake")
    monkeypatch.setenv("LLM_API_KEY", "fake")
    get_settings.cache_clear()

    gate = BudgetGate()
    _set_loaded(gate, Decimal("5"))
    gate.check_or_raise()


def test_check_or_raise_raises_when_over_budget(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "fake")
    monkeypatch.setenv("LLM_API_KEY", "fake")
    get_settings.cache_clear()

    gate = BudgetGate()
    _set_loaded(gate, Decimal("5.01"))
    with pytest.raises(BudgetExceededError) as exc_info:
        gate.check_or_raise()
    assert exc_info.value.current_spend == Decimal("5.01")
    assert exc_info.value.budget == Decimal("5")


def test_record_increments_in_place():
    gate = BudgetGate()
    gate._spend = Decimal("3")
    gate.record(Decimal("0.5"))
    assert gate._spend == Decimal("3.5")


def test_record_zero_no_op():
    gate = BudgetGate()
    gate._spend = Decimal("3")
    gate.record(Decimal("0"))
    assert gate._spend == Decimal("3")


def test_record_negative_raises():
    gate = BudgetGate()
    with pytest.raises(ValueError, match="non-negative"):
        gate.record(Decimal("-0.01"))


def test_record_does_not_call_check():
    gate = BudgetGate()
    spy = MagicMock()
    gate.check_or_raise = spy  # type: ignore[method-assign]
    gate.record(Decimal("100"))
    spy.assert_not_called()


def test_refresh_on_cold_start(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "fake")
    monkeypatch.setenv("LLM_API_KEY", "fake")
    get_settings.cache_clear()

    gate = BudgetGate()
    spy = MagicMock()
    gate._refresh_from_db = spy  # type: ignore[method-assign]
    gate.check_or_raise()
    spy.assert_called_once()


def test_refresh_on_ttl_expired(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "fake")
    monkeypatch.setenv("LLM_API_KEY", "fake")
    get_settings.cache_clear()

    gate = BudgetGate()
    _set_loaded(
        gate,
        Decimal("1"),
        loaded_at=datetime.now(UTC) - timedelta(hours=2),
    )
    spy = MagicMock()
    gate._refresh_from_db = spy  # type: ignore[method-assign]
    gate.check_or_raise()
    spy.assert_called_once()


def test_no_refresh_within_ttl(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "fake")
    monkeypatch.setenv("LLM_API_KEY", "fake")
    get_settings.cache_clear()

    gate = BudgetGate()
    _set_loaded(
        gate,
        Decimal("1"),
        loaded_at=datetime.now(UTC) - timedelta(minutes=30),
    )
    spy = MagicMock()
    gate._refresh_from_db = spy  # type: ignore[method-assign]
    gate.check_or_raise()
    spy.assert_not_called()


def test_refresh_on_month_rollover(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "fake")
    monkeypatch.setenv("LLM_API_KEY", "fake")
    get_settings.cache_clear()

    gate = BudgetGate()
    _set_loaded(gate, Decimal("1"), month=date(2026, 4, 1))
    monkeypatch.setattr("polaris.llm.budget._current_month", lambda: date(2026, 5, 1))

    spy = MagicMock()
    gate._refresh_from_db = spy  # type: ignore[method-assign]
    gate.check_or_raise()
    spy.assert_called_once()


def test_refresh_failure_keeps_old_values(monkeypatch, log_sink):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "fake")
    monkeypatch.setenv("LLM_API_KEY", "fake")
    get_settings.cache_clear()

    gate = BudgetGate()
    _set_loaded(
        gate,
        Decimal("3"),
        loaded_at=datetime.now(UTC) - timedelta(hours=2),
    )
    original_loaded_at = gate._loaded_at

    from contextlib import contextmanager

    @contextmanager
    def broken():
        raise RuntimeError("boom")
        yield  # pragma: no cover

    monkeypatch.setattr("polaris.llm.budget.get_session", broken)

    gate.check_or_raise()
    assert gate._spend == Decimal("3")
    assert gate._loaded_at == original_loaded_at
    assert "budget refresh failed" in log_sink.getvalue()


def test_refresh_failure_cold_start_permissive(monkeypatch, log_sink):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "fake")
    monkeypatch.setenv("LLM_API_KEY", "fake")
    get_settings.cache_clear()

    from contextlib import contextmanager

    @contextmanager
    def broken():
        raise RuntimeError("boom")
        yield  # pragma: no cover

    monkeypatch.setattr("polaris.llm.budget.get_session", broken)

    gate = BudgetGate()
    gate.check_or_raise()
    assert gate._spend == Decimal("0")
    assert gate._loaded_at is not None


def test_snapshot_returns_frozen(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "fake")
    monkeypatch.setenv("LLM_API_KEY", "fake")
    get_settings.cache_clear()

    gate = BudgetGate()
    snap = gate.snapshot()
    assert isinstance(snap, BudgetSnapshot)
    with pytest.raises(dataclasses.FrozenInstanceError):
        snap.current_spend = Decimal("999")  # type: ignore[misc]


def test_get_budget_gate_singleton():
    a = get_budget_gate()
    b = get_budget_gate()
    assert a is b


def test_callback_on_llm_start_calls_check_or_raise(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "fake")
    monkeypatch.setenv("LLM_API_KEY", "fake")
    get_settings.cache_clear()

    gate = BudgetGate()
    spy = MagicMock()
    gate.check_or_raise = spy  # type: ignore[method-assign]
    handler = BudgetGateCallbackHandler(gate=gate)
    handler.on_llm_start({}, [], run_id=uuid4(), metadata={})
    spy.assert_called_once()


def test_callback_on_llm_start_raises_when_over_budget(monkeypatch, log_sink):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "fake")
    monkeypatch.setenv("LLM_API_KEY", "fake")
    get_settings.cache_clear()

    gate = BudgetGate()
    _set_loaded(gate, Decimal("999"))
    handler = BudgetGateCallbackHandler(gate=gate)
    with pytest.raises(BudgetExceededError):
        handler.on_llm_start({}, [], run_id=uuid4(), metadata={"function_role": "orchestrator"})
    assert "blocked by budget gate" in log_sink.getvalue()


def test_callback_on_llm_end_calls_record_with_cost_estimate(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "fake")
    monkeypatch.setenv("LLM_API_KEY", "fake")
    get_settings.cache_clear()

    gate = BudgetGate()
    record_spy = MagicMock()
    gate.record = record_spy  # type: ignore[method-assign]
    monkeypatch.setattr(
        "polaris.llm.budget.cost_estimate",
        MagicMock(return_value=Decimal("0.5")),
    )

    handler = BudgetGateCallbackHandler(gate=gate)
    result = LLMResult(
        generations=[[Generation(text="x")]],
        llm_output={"token_usage": {"prompt_tokens": 100, "completion_tokens": 50}},
    )
    handler.on_llm_end(
        result,
        run_id=uuid4(),
        metadata={
            "function_role": "orchestrator",
            "provider": "anthropic",
            "model": "claude-sonnet-4-6",
        },
    )
    record_spy.assert_called_once_with(Decimal("0.5"))


def test_callback_on_llm_error_does_not_record():
    gate = BudgetGate()
    spy = MagicMock()
    gate.record = spy  # type: ignore[method-assign]
    handler = BudgetGateCallbackHandler(gate=gate)
    handler.on_llm_error(RuntimeError("x"), run_id=uuid4(), metadata={})
    spy.assert_not_called()


def test_callback_on_llm_end_reuses_metadata_captured_at_start(monkeypatch):
    """LangChain only passes `metadata` to on_*_start, not on_llm_end.
    Regression: end hook must reuse what start stored, otherwise the gate
    cache never increments and the budget is silently bypassed.
    """
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "fake")
    monkeypatch.setenv("LLM_API_KEY", "fake")
    get_settings.cache_clear()

    gate = BudgetGate()
    record_spy = MagicMock()
    gate.record = record_spy  # type: ignore[method-assign]
    monkeypatch.setattr(
        "polaris.llm.budget.cost_estimate", MagicMock(return_value=Decimal("0.7"))
    )

    handler = BudgetGateCallbackHandler(gate=gate)
    rid = uuid4()
    md = {
        "function_role": "orchestrator",
        "provider": "openai",
        "model": "gpt-4o-mini",
    }
    handler.on_llm_start({}, [], run_id=rid, metadata=md)
    result = LLMResult(
        generations=[[Generation(text="x")]],
        llm_output={"token_usage": {"prompt_tokens": 50, "completion_tokens": 10}},
    )
    handler.on_llm_end(result, run_id=rid)  # no metadata kwarg
    record_spy.assert_called_once_with(Decimal("0.7"))


def test_callback_on_chat_model_start_captures_metadata(monkeypatch):
    """Chat models dispatch on_chat_model_start, not on_llm_start. Regression:
    without this hook the gate sees no metadata and silently drops the record.
    """
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "fake")
    monkeypatch.setenv("LLM_API_KEY", "fake")
    get_settings.cache_clear()

    gate = BudgetGate()
    record_spy = MagicMock()
    gate.record = record_spy  # type: ignore[method-assign]
    monkeypatch.setattr(
        "polaris.llm.budget.cost_estimate", MagicMock(return_value=Decimal("0.3"))
    )

    handler = BudgetGateCallbackHandler(gate=gate)
    rid = uuid4()
    md = {
        "function_role": "agent_quality_of_life",
        "provider": "anthropic",
        "model": "claude-sonnet-4-6",
    }
    handler.on_chat_model_start({}, [], run_id=rid, metadata=md)
    result = LLMResult(
        generations=[[Generation(text="x")]],
        llm_output={"token_usage": {"prompt_tokens": 80, "completion_tokens": 40}},
    )
    handler.on_llm_end(result, run_id=rid)
    record_spy.assert_called_once_with(Decimal("0.3"))
