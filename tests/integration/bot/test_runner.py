import io
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import telegram.error
from loguru import logger
from telegram import Chat, Update
from telegram.ext import MessageHandler, filters

from polaris.entrypoints.bot import handlers, runner, sender
from polaris.infra.config import get_settings


@pytest.fixture(autouse=True)
def _reset_settings_cache(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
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


def _make_update(
    chat_id: int | None = 123,
    update_id: int = 1,
    with_text: bool = True,
    user_id: int | None = 456,
) -> Update:
    update = MagicMock(spec=Update)
    update.update_id = update_id
    if chat_id is None:
        update.effective_chat = None
    else:
        chat = MagicMock(spec=Chat)
        chat.id = chat_id
        update.effective_chat = chat
    if user_id is None:
        update.effective_user = None
    else:
        user = MagicMock()
        user.id = user_id
        update.effective_user = user
    if with_text:
        message = MagicMock()
        message.text = "hi"
        message.reply_text = AsyncMock()
        update.message = message
        update.effective_message = message
    else:
        update.message = None
        update.effective_message = None
    return update


def _make_context() -> MagicMock:
    ctx = MagicMock()
    ctx.bot = MagicMock()
    ctx.bot.send_message = AsyncMock()
    return ctx


def test_application_builder_uses_token_from_settings(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "fake-token-123")
    monkeypatch.setenv("LLM_API_KEY", "fake")
    get_settings.cache_clear()

    application = runner._build_application()
    assert application.bot.token == "fake-token-123"


def test_register_handlers_adds_document_callback_and_text_handlers(monkeypatch):
    """Registers /start command + Document + CallbackQuery + Voice/Audio +
    Text-without-command handlers, in that priority order."""
    from telegram.ext import CallbackQueryHandler, CommandHandler

    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "fake-token-456")
    monkeypatch.setenv("LLM_API_KEY", "fake")
    get_settings.cache_clear()

    application = runner._build_application()
    handlers.register_handlers(application)

    assert list(application.handlers.keys()) == [0]
    group = application.handlers[0]
    assert len(group) == 5
    assert isinstance(group[0], CommandHandler)
    assert isinstance(group[1], MessageHandler)
    assert isinstance(group[2], CallbackQueryHandler)
    assert isinstance(group[3], MessageHandler)
    assert isinstance(group[4], MessageHandler)
    assert filters is not None  # keep import alive


@pytest.mark.asyncio
async def test_handle_message_delegates_to_orchestrator(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "fake")
    monkeypatch.setenv("LLM_API_KEY", "fake")
    monkeypatch.setenv("AUTHORIZED_TELEGRAM_IDS", "456")
    get_settings.cache_clear()

    captured: dict = {}

    async def _fake_orchestrator(text: str, uid: int) -> str:
        captured["text"] = text
        captured["uid"] = uid
        return "orchestrator-reply"

    monkeypatch.setattr("polaris.entrypoints.bot.handlers.run_orchestrator", _fake_orchestrator)

    update = _make_update(chat_id=123)
    ctx = _make_context()

    await handlers.handle_message(update, ctx)

    assert captured == {"text": "hi", "uid": 456}
    update.message.reply_text.assert_awaited_once_with("orchestrator-reply")


@pytest.mark.asyncio
async def test_handle_message_no_chat_logs_warning_and_returns(log_sink):
    update = _make_update(chat_id=None, update_id=42)
    ctx = _make_context()

    await handlers.handle_message(update, ctx)

    ctx.bot.send_message.assert_not_called()
    output = log_sink.getvalue()
    assert "WARNING" in output
    assert "no" in output.lower() or "without" in output.lower()


@pytest.mark.asyncio
async def test_handle_message_handles_non_text_messages(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "fake")
    monkeypatch.setenv("LLM_API_KEY", "fake")
    monkeypatch.setenv("AUTHORIZED_TELEGRAM_IDS", "456")
    get_settings.cache_clear()

    update = _make_update(chat_id=7, with_text=False)
    ctx = _make_context()

    # Should be a no-op when there's no text — orchestrator must not be called.
    called = {"count": 0}

    async def _fake(text: str, uid: int) -> str:
        called["count"] += 1
        return "x"

    monkeypatch.setattr("polaris.entrypoints.bot.handlers.run_orchestrator", _fake)
    await handlers.handle_message(update, ctx)
    assert called["count"] == 0
    ctx.bot.send_message.assert_not_called()


@pytest.mark.asyncio
async def test_send_message_logs_chat_id_and_length_only(log_sink):
    bot = MagicMock()
    bot.send_message = AsyncMock()
    secret = "secret payload here"

    await sender.send_message(bot, 42, secret)

    output = log_sink.getvalue()
    assert "chat_id=42" in output
    assert f"len={len(secret)}" in output
    assert secret not in output


@pytest.mark.asyncio
async def test_send_message_propagates_telegram_error():
    bot = MagicMock()
    bot.send_message = AsyncMock(side_effect=telegram.error.NetworkError("boom"))

    with pytest.raises(telegram.error.NetworkError):
        await sender.send_message(bot, 1, "x")


def test_run_polling_called_without_webhook_args(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "fake-run-1")
    monkeypatch.setenv("LLM_API_KEY", "fake")
    get_settings.cache_clear()

    spy = MagicMock(return_value=None)
    with patch("telegram.ext.Application.run_polling", spy):
        runner.run_bot()

    spy.assert_called_once()
    forbidden = {"webhook_url", "listen", "port", "url_path"}
    used_kwargs = set(spy.call_args.kwargs.keys())
    assert forbidden.isdisjoint(used_kwargs), f"forbidden args present: {forbidden & used_kwargs}"


def test_run_bot_logs_shutdown_message(monkeypatch, log_sink):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "fake-run-2")
    monkeypatch.setenv("LLM_API_KEY", "fake")
    get_settings.cache_clear()

    with patch("telegram.ext.Application.run_polling", MagicMock(return_value=None)):
        runner.run_bot()

    output = log_sink.getvalue()
    assert "polaris bot shutdown complete" in output


def test_token_redacted_in_logs(monkeypatch, tmp_path):
    from polaris.infra.observability import configure_logging

    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "fake-x")
    monkeypatch.setenv("LLM_API_KEY", "fake")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    get_settings.cache_clear()

    configure_logging()
    fake_token = "1234567890:ABCDEFghIJKlmnoPQrstuvWXYZ-1234567890abcd"

    redaction_buf = io.StringIO()
    sink_id = logger.add(redaction_buf, level="DEBUG", format="{message}")
    try:
        logger.info("calling https://api.telegram.org/bot{}/getUpdates", fake_token)
    finally:
        logger.remove(sink_id)

    assert fake_token not in redaction_buf.getvalue()


def test_run_bot_sync_wraps_runner():
    spy = MagicMock(return_value=None)
    with patch.object(runner, "run_bot", spy):
        runner.run_bot_sync()
    spy.assert_called_once()
