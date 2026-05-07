from unittest.mock import MagicMock


def mock_structured_output(monkeypatch, target: str, return_value):
    mock = MagicMock(return_value=return_value)
    monkeypatch.setattr(target, mock)
    return mock


def mock_get_llm(monkeypatch, target: str = "polaris.infra.llm.factory.get_llm"):
    mock = MagicMock(return_value=MagicMock())
    monkeypatch.setattr(target, mock)
    return mock
