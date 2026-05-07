"""Integration tests for AlertFormatterService LLM path (feature 48)."""

from __future__ import annotations

import io
from unittest.mock import MagicMock

import pytest
from loguru import logger

from polaris.alerts.domain.services.formatter import AlertFormatterService
from polaris.alerts.domain.services.triggers import AlertTrigger
from polaris.infra.config import get_settings
from polaris.infra.llm import BudgetExceededError, StructuredOutputError


@pytest.fixture(autouse=True)
def _settings_reset(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "fake")
    monkeypatch.setenv("LLM_API_KEY", "fake")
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


def _trigger(alert_id="bills_due_today") -> AlertTrigger:
    return AlertTrigger(
        alert_id=alert_id,
        dedup_key="x",
        payload={
            "entry_id": "1",
            "description": "Aluguel",
            "value": "1500.00",
            "due_date": "2026-05-15",
        },
    )


def _patch_get_llm(monkeypatch, side_effect):
    chat = MagicMock()
    runnable = MagicMock()
    runnable.invoke = MagicMock(side_effect=side_effect)
    chat.with_structured_output = MagicMock(return_value=runnable)
    monkeypatch.setattr(
        "polaris.alerts.domain.services.formatter.get_llm",
        lambda role, session=None: chat,
    )
    return chat, runnable


def test_format_calls_llm_when_enabled(monkeypatch) -> None:
    from polaris.schemas.alert_formatter import AlertFormatterOutput

    out = AlertFormatterOutput(message="Bom dia! Aluguel vence hoje.")
    _patch_get_llm(monkeypatch, [out])

    result = AlertFormatterService().format([_trigger()], locale="pt-BR")
    assert result == "Bom dia! Aluguel vence hoje."


def test_format_disabled_uses_fallback(monkeypatch) -> None:
    monkeypatch.setenv("ALERT_FORMATTER_ENABLED", "false")
    get_settings.cache_clear()
    chat = MagicMock()
    chat.with_structured_output = MagicMock(side_effect=AssertionError("LLM should not be called"))
    monkeypatch.setattr(
        "polaris.alerts.domain.services.formatter.get_llm",
        lambda role, session=None: chat,
    )

    result = AlertFormatterService().format([_trigger()], locale="pt-BR")
    assert "Aluguel" in result
    assert "[bills_due_today]" not in result


def test_format_falls_back_on_schema_error(monkeypatch, log_sink) -> None:
    err = StructuredOutputError("boom", attempts=3, last_error=None, schema=object)
    _patch_get_llm(monkeypatch, [err])

    result = AlertFormatterService().format([_trigger()], locale="pt-BR")
    assert "Aluguel" in result
    output = log_sink.getvalue()
    assert "WARNING" in output
    assert "schema" in output


def test_format_falls_back_on_budget(monkeypatch, log_sink) -> None:
    from datetime import date as _date
    from decimal import Decimal as _Decimal

    err = BudgetExceededError(
        current_spend=_Decimal("10"),
        budget=_Decimal("5"),
        month=_date(2026, 5, 1),
        reset_date=_date(2026, 6, 1),
    )
    _patch_get_llm(monkeypatch, [err])

    result = AlertFormatterService().format([_trigger()], locale="pt-BR")
    assert "Aluguel" in result
    output = log_sink.getvalue()
    assert "WARNING" in output
    assert "budget" in output


def test_format_empty_triggers_returns_empty_no_llm(monkeypatch) -> None:
    chat = MagicMock()
    chat.with_structured_output = MagicMock(side_effect=AssertionError("LLM should not be called"))
    monkeypatch.setattr(
        "polaris.alerts.domain.services.formatter.get_llm",
        lambda role, session=None: chat,
    )

    result = AlertFormatterService().format([], locale="pt-BR")
    assert result == ""


def test_format_logs_no_payload_content(monkeypatch, log_sink) -> None:
    from polaris.schemas.alert_formatter import AlertFormatterOutput

    out = AlertFormatterOutput(message="Bom dia")
    _patch_get_llm(monkeypatch, [out])

    AlertFormatterService().format([_trigger()], locale="pt-BR")
    output = log_sink.getvalue()
    assert "Aluguel" not in output
    assert "triggers_count=1" in output or "triggers_count" in output


def test_format_falls_back_on_unexpected_exception(monkeypatch, log_sink) -> None:
    _patch_get_llm(monkeypatch, [RuntimeError("network gone")])

    result = AlertFormatterService().format([_trigger()], locale="pt-BR")
    assert "Aluguel" in result
    output = log_sink.getvalue()
    assert "WARNING" in output
    assert "unknown" in output
