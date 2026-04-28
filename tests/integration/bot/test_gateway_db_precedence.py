from contextlib import contextmanager
from unittest.mock import MagicMock

from telegram import Chat, Update, User

from polaris.bot import gateway
from polaris.config import get_settings
from polaris.users import AuthorizedUserService


def _make_update(user_id: int) -> Update:
    update = MagicMock(spec=Update)
    u = MagicMock(spec=User)
    u.id = user_id
    update.effective_user = u
    chat = MagicMock(spec=Chat)
    chat.id = user_id
    update.effective_chat = chat
    return update


def test_gateway_uses_db_when_present(cli_db, monkeypatch):
    engine, fake_get_session = cli_db
    monkeypatch.setenv("AUTHORIZED_TELEGRAM_IDS", "")
    get_settings.cache_clear()

    with fake_get_session() as session:
        AuthorizedUserService(session).add(100)
        session.commit()

    update = _make_update(user_id=100)
    assert gateway.authorize_or_log(update) is True


def test_gateway_env_only_when_db_empty(cli_db, monkeypatch):
    monkeypatch.setenv("AUTHORIZED_TELEGRAM_IDS", "200")
    get_settings.cache_clear()

    update_authorized = _make_update(user_id=200)
    assert gateway.authorize_or_log(update_authorized) is True

    update_outsider = _make_update(user_id=999)
    assert gateway.authorize_or_log(update_outsider) is False


def test_gateway_bootstrap_when_both_empty(cli_db, monkeypatch):
    monkeypatch.setenv("AUTHORIZED_TELEGRAM_IDS", "")
    get_settings.cache_clear()

    update = _make_update(user_id=555)
    assert gateway.authorize_or_log(update) is False


def test_gateway_db_overrides_env(cli_db, monkeypatch):
    engine, fake_get_session = cli_db
    monkeypatch.setenv("AUTHORIZED_TELEGRAM_IDS", "100,200")
    get_settings.cache_clear()

    with fake_get_session() as session:
        AuthorizedUserService(session).add(100)
        session.commit()

    update = _make_update(user_id=200)
    assert gateway.authorize_or_log(update) is False


def test_gateway_handles_db_failure_gracefully(cli_db, monkeypatch):
    monkeypatch.setenv("AUTHORIZED_TELEGRAM_IDS", "100")
    get_settings.cache_clear()

    @contextmanager
    def broken():
        raise RuntimeError("db down")
        yield  # pragma: no cover

    monkeypatch.setattr("polaris.bot.gateway.get_session", broken)

    update = _make_update(user_id=100)
    assert gateway.authorize_or_log(update) is True
