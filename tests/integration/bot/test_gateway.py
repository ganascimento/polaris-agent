import io
from unittest.mock import AsyncMock, MagicMock

import pytest
from loguru import logger
from telegram import Chat, Update, User

from polaris.entrypoints.bot import gateway, handlers
from polaris.infra.config import get_settings


@pytest.fixture(autouse=True)
def _reset_settings_cache(tmp_path, monkeypatch):
    # pydantic-settings resolves env_file relative to cwd; chdir away from the
    # repo so a developer's local .env doesn't leak into these tests.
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
    user_id: int | None,
    chat_id: int | None = 123,
    update_id: int = 1,
) -> Update:
    update = MagicMock(spec=Update)
    update.update_id = update_id
    if user_id is None:
        update.effective_user = None
    else:
        u = MagicMock(spec=User)
        u.id = user_id
        update.effective_user = u
    if chat_id is None:
        update.effective_chat = None
    else:
        chat = MagicMock(spec=Chat)
        chat.id = chat_id
        update.effective_chat = chat
    return update


def _make_context() -> MagicMock:
    ctx = MagicMock()
    ctx.bot = MagicMock()
    ctx.bot.send_message = AsyncMock()
    return ctx


def test_is_authorized_empty_list_blocks_all():
    assert gateway.is_authorized(123, []) is False
    assert gateway.is_authorized(0, []) is False


def test_is_authorized_in_list_returns_true():
    assert gateway.is_authorized(123, [123, 456]) is True


def test_is_authorized_not_in_list_returns_false():
    assert gateway.is_authorized(789, [123, 456]) is False


def test_authorize_or_log_bootstrap_logs_id_and_returns_false(monkeypatch, log_sink):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "fake")
    monkeypatch.setenv("LLM_API_KEY", "fake")
    monkeypatch.setenv("AUTHORIZED_TELEGRAM_IDS", "")
    get_settings.cache_clear()

    update = _make_update(user_id=42)
    assert gateway.authorize_or_log(update) is False

    output = log_sink.getvalue()
    assert "INFO" in output
    assert "[BOOTSTRAP]" in output
    assert "telegram_user_id=42" in output
    assert "AUTHORIZED_TELEGRAM_IDS" in output


def test_authorize_or_log_authorized_returns_true_no_log(monkeypatch, log_sink):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "fake")
    monkeypatch.setenv("LLM_API_KEY", "fake")
    monkeypatch.setenv("AUTHORIZED_TELEGRAM_IDS", "100,200")
    get_settings.cache_clear()

    update = _make_update(user_id=100)
    assert gateway.authorize_or_log(update) is True

    output = log_sink.getvalue()
    assert "[BOOTSTRAP]" not in output
    assert "unauthorized" not in output


def test_authorize_or_log_unauthorized_returns_false_warns(monkeypatch, log_sink):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "fake")
    monkeypatch.setenv("LLM_API_KEY", "fake")
    monkeypatch.setenv("AUTHORIZED_TELEGRAM_IDS", "100,200")
    get_settings.cache_clear()

    update = _make_update(user_id=999)
    assert gateway.authorize_or_log(update) is False

    output = log_sink.getvalue()
    assert "WARNING" in output
    assert "unauthorized" in output
    assert "999" in output


def test_authorize_or_log_no_effective_user_returns_false_silently(monkeypatch, log_sink):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "fake")
    monkeypatch.setenv("LLM_API_KEY", "fake")
    monkeypatch.setenv("AUTHORIZED_TELEGRAM_IDS", "100")
    get_settings.cache_clear()

    update = _make_update(user_id=None)
    assert gateway.authorize_or_log(update) is False

    output = log_sink.getvalue()
    assert "[BOOTSTRAP]" not in output
    assert "unauthorized" not in output


def test_authorize_or_log_uses_settings_not_env_directly(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "fake")
    monkeypatch.setenv("LLM_API_KEY", "fake")
    monkeypatch.setenv("AUTHORIZED_TELEGRAM_IDS", "")
    get_settings.cache_clear()

    fake_settings = MagicMock()
    fake_settings.authorized_telegram_ids = [7]
    monkeypatch.setattr(gateway, "get_settings", lambda: fake_settings)

    update = _make_update(user_id=7)
    assert gateway.authorize_or_log(update) is True


@pytest.mark.asyncio
async def test_handle_message_outsider_skips_send(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "fake")
    monkeypatch.setenv("LLM_API_KEY", "fake")
    monkeypatch.setenv("AUTHORIZED_TELEGRAM_IDS", "100")
    get_settings.cache_clear()

    update = _make_update(user_id=999)
    ctx = _make_context()
    await handlers.handle_message(update, ctx)

    ctx.bot.send_message.assert_not_called()


@pytest.mark.asyncio
async def test_handle_message_bootstrap_skips_send_but_logs(monkeypatch, log_sink):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "fake")
    monkeypatch.setenv("LLM_API_KEY", "fake")
    monkeypatch.setenv("AUTHORIZED_TELEGRAM_IDS", "")
    get_settings.cache_clear()

    update = _make_update(user_id=555)
    ctx = _make_context()
    await handlers.handle_message(update, ctx)

    ctx.bot.send_message.assert_not_called()
    assert "[BOOTSTRAP]" in log_sink.getvalue()


@pytest.mark.asyncio
async def test_handle_message_authorized_delegates_to_orchestrator(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "fake")
    monkeypatch.setenv("LLM_API_KEY", "fake")
    monkeypatch.setenv("AUTHORIZED_TELEGRAM_IDS", "42")
    get_settings.cache_clear()

    update = _make_update(user_id=42, chat_id=42)
    message = MagicMock()
    message.text = "olá polaris"
    message.reply_text = AsyncMock()
    update.effective_message = message
    ctx = _make_context()

    captured: dict = {}

    async def _fake(text: str, uid: int) -> str:
        captured["text"] = text
        captured["uid"] = uid
        return "orchestrator-output"

    monkeypatch.setattr("polaris.entrypoints.bot.handlers.run_orchestrator", _fake)

    await handlers.handle_message(update, ctx)

    assert captured == {"text": "olá polaris", "uid": 42}
    message.reply_text.assert_awaited_once_with("orchestrator-output")
