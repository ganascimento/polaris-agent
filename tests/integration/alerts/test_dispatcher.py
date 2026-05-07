"""Tests for AlertDispatcher (feature 49)."""

from __future__ import annotations

import io
from datetime import UTC, date, datetime
from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock

import pytest
from loguru import logger
from sqlalchemy.orm import Session
from telegram.error import TelegramError

from polaris.alerts.domain.services.dispatcher import AlertDispatcher, AlertDispatchResult
from polaris.alerts.domain.services.triggers import AlertTrigger
from polaris.infra.config import get_settings
from tests.integration.alerts.conftest import make_entry


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "fake")
    monkeypatch.setenv("LLM_API_KEY", "fake")
    monkeypatch.setenv("ALERT_FORMATTER_ENABLED", "false")  # use fallback for determinism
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


def _trigger(alert_id="bills_due_today", dedup="x") -> AlertTrigger:
    return AlertTrigger(
        alert_id=alert_id,
        dedup_key=dedup,
        payload={
            "entry_id": "1",
            "description": "Aluguel",
            "value": "1500.00",
            "due_date": "2026-05-15",
        },
    )


def _add_authorized_user(session: Session, telegram_id: int) -> None:
    from polaris.users.repository import AuthorizedUserRepository

    AuthorizedUserRepository(session).add(telegram_id, label="primary")
    session.flush()


def test_run_no_triggers_returns_early(seeded_config: Session) -> None:
    bot = MagicMock()
    bot.send_message = AsyncMock()
    catalog = MagicMock()
    catalog.evaluate = MagicMock(return_value=[])

    result = AlertDispatcher(seeded_config, bot=bot, catalog=catalog).run(
        now=datetime(2026, 5, 15, 8, 0, tzinfo=UTC), header="morning"
    )

    assert isinstance(result, AlertDispatchResult)
    assert result.triggers == []
    assert result.sent is False
    bot.send_message.assert_not_called()


def test_run_calls_evaluate_format_send_in_order(seeded_config: Session) -> None:
    _add_authorized_user(seeded_config, 12345)
    bot = MagicMock()
    bot.send_message = AsyncMock()
    catalog = MagicMock()
    catalog.evaluate = MagicMock(return_value=[_trigger()])
    formatter = MagicMock()
    formatter.format = MagicMock(return_value="Bom dia! Aluguel vence hoje.")
    history = MagicMock()
    history.filter_new = MagicMock(side_effect=lambda triggers, **_: triggers)
    history.persist_with_notified_at = MagicMock()

    result = AlertDispatcher(
        seeded_config,
        bot=bot,
        catalog=catalog,
        formatter=formatter,
        history=history,
    ).run(now=datetime(2026, 5, 15, 8, 0, tzinfo=UTC), header="morning")

    assert result.sent is True
    bot.send_message.assert_awaited_once()
    args, kwargs = bot.send_message.call_args
    assert kwargs["chat_id"] == 12345
    assert kwargs["text"] == "Bom dia! Aluguel vence hoje."
    history.persist_with_notified_at.assert_called_once()


def test_run_filters_via_history(seeded_config: Session) -> None:
    _add_authorized_user(seeded_config, 12345)
    bot = MagicMock()
    bot.send_message = AsyncMock()
    catalog = MagicMock()
    catalog.evaluate = MagicMock(return_value=[_trigger(dedup="a"), _trigger(dedup="b")])
    formatter = MagicMock()
    formatter.format = MagicMock(return_value="msg")
    history = MagicMock()
    history.filter_new = MagicMock(side_effect=lambda triggers, **_: triggers[:1])
    history.persist_with_notified_at = MagicMock()

    result = AlertDispatcher(
        seeded_config,
        bot=bot,
        catalog=catalog,
        formatter=formatter,
        history=history,
    ).run(now=datetime(2026, 5, 15, 8, 0, tzinfo=UTC), header="morning")

    assert len(result.triggers) == 1
    formatter.format.assert_called_once()
    args, _ = formatter.format.call_args
    assert len(args[0]) == 1


def test_run_skips_send_when_no_authorized_user(
    seeded_config: Session, log_sink: io.StringIO
) -> None:
    bot = MagicMock()
    bot.send_message = AsyncMock()
    catalog = MagicMock()
    catalog.evaluate = MagicMock(return_value=[_trigger()])
    formatter = MagicMock()
    formatter.format = MagicMock(return_value="msg")
    history = MagicMock()
    history.filter_new = MagicMock(side_effect=lambda triggers, **_: triggers)
    history.persist_with_notified_at = MagicMock()

    result = AlertDispatcher(
        seeded_config,
        bot=bot,
        catalog=catalog,
        formatter=formatter,
        history=history,
    ).run(now=datetime(2026, 5, 15, 8, 0, tzinfo=UTC), header="morning")

    bot.send_message.assert_not_called()
    assert result.sent is False
    assert "no authorized user" in log_sink.getvalue()
    history.persist_with_notified_at.assert_called_once()
    _, kwargs = history.persist_with_notified_at.call_args
    assert kwargs.get("notified_at") is None


def test_run_persists_history_on_send_failure(
    seeded_config: Session, log_sink: io.StringIO
) -> None:
    _add_authorized_user(seeded_config, 12345)
    bot = MagicMock()
    bot.send_message = AsyncMock(side_effect=TelegramError("boom"))
    catalog = MagicMock()
    catalog.evaluate = MagicMock(return_value=[_trigger()])
    formatter = MagicMock()
    formatter.format = MagicMock(return_value="msg")
    history = MagicMock()
    history.filter_new = MagicMock(side_effect=lambda triggers, **_: triggers)
    history.persist_with_notified_at = MagicMock()

    result = AlertDispatcher(
        seeded_config,
        bot=bot,
        catalog=catalog,
        formatter=formatter,
        history=history,
    ).run(now=datetime(2026, 5, 15, 8, 0, tzinfo=UTC), header="morning")

    assert result.sent is False
    history.persist_with_notified_at.assert_called_once()
    _, kwargs = history.persist_with_notified_at.call_args
    assert kwargs.get("notified_at") is None
    assert "ERROR" in log_sink.getvalue()


def test_run_uses_active_locale(seeded_config: Session, monkeypatch) -> None:
    _add_authorized_user(seeded_config, 12345)
    from polaris.infra.i18n.service import LocaleConfigService

    LocaleConfigService(seeded_config).set("en-US")
    seeded_config.flush()

    bot = MagicMock()
    bot.send_message = AsyncMock()
    catalog = MagicMock()
    catalog.evaluate = MagicMock(return_value=[_trigger()])
    formatter = MagicMock()
    formatter.format = MagicMock(return_value="msg")
    history = MagicMock()
    history.filter_new = MagicMock(side_effect=lambda triggers, **_: triggers)
    history.persist_with_notified_at = MagicMock()

    AlertDispatcher(
        seeded_config,
        bot=bot,
        catalog=catalog,
        formatter=formatter,
        history=history,
    ).run(now=datetime(2026, 5, 15, 8, 0, tzinfo=UTC), header="morning")

    _, kwargs = formatter.format.call_args
    assert kwargs["locale"] == "en-US"


def test_run_real_e2e_with_seeded_db(seeded_config: Session) -> None:
    today = date(2026, 5, 15)
    _add_authorized_user(seeded_config, 99)
    make_entry(
        seeded_config,
        template_id=None,
        reference_month="2026-05",
        description="Aluguel",
        category="housing",
        due_date=today,
        value=Decimal("1500.00"),
    )
    bot = MagicMock()
    bot.send_message = AsyncMock()
    history = MagicMock()
    history.filter_new = MagicMock(side_effect=lambda triggers, **_: triggers)
    history.persist_with_notified_at = MagicMock()

    result = AlertDispatcher(seeded_config, bot=bot, history=history).run(
        now=datetime(2026, 5, 15, 8, 0, tzinfo=UTC), header="morning"
    )

    assert result.sent is True
    bot.send_message.assert_awaited_once()
