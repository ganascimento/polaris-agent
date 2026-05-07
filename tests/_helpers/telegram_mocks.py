from unittest.mock import MagicMock


def mock_telegram_send(monkeypatch, target: str = "polaris.entrypoints.bot.sender.send_message"):
    mock = MagicMock()
    monkeypatch.setattr(target, mock)
    return mock
