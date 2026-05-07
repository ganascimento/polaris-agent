from unittest.mock import MagicMock

from tests._helpers.telegram_mocks import mock_telegram_send


def test_mock_telegram_send_default_target(monkeypatch):
    mock = mock_telegram_send(monkeypatch)
    from polaris.entrypoints.bot.sender import send_message

    assert isinstance(mock, MagicMock)
    assert send_message is mock


def test_mock_telegram_send_records_calls(monkeypatch):
    mock = mock_telegram_send(monkeypatch)
    from polaris.entrypoints.bot.sender import send_message

    send_message(bot="b", chat_id=42, text="hello")
    assert mock.call_count == 1
    assert mock.call_args.kwargs == {"bot": "b", "chat_id": 42, "text": "hello"}


def test_mock_telegram_send_accepts_explicit_target(monkeypatch):
    import sys
    import types

    fake_module = types.ModuleType("_fake_send_target")
    fake_module.send = lambda *a, **kw: "real"
    sys.modules["_fake_send_target"] = fake_module

    mock = mock_telegram_send(monkeypatch, target="_fake_send_target.send")
    from _fake_send_target import send

    send("payload")
    assert mock.call_count == 1
