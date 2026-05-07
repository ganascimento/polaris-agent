from unittest.mock import MagicMock

from tests._helpers.llm_mocks import mock_get_llm, mock_structured_output


def test_mock_structured_output_returns_mock_with_value(monkeypatch):
    sentinel = object()
    mock = mock_structured_output(
        monkeypatch, "polaris.infra.llm.structured.structured_output", sentinel
    )
    from polaris.infra.llm.structured import structured_output

    assert structured_output() is sentinel
    assert isinstance(mock, MagicMock)
    assert mock.call_count == 1


def test_mock_structured_output_records_calls(monkeypatch):
    mock = mock_structured_output(
        monkeypatch, "polaris.infra.llm.structured.structured_output", "ok"
    )
    from polaris.infra.llm.structured import structured_output

    structured_output("a", b=2)
    assert mock.call_args.args == ("a",)
    assert mock.call_args.kwargs == {"b": 2}


def test_mock_get_llm_default_target(monkeypatch):
    mock = mock_get_llm(monkeypatch)
    from polaris.infra.llm.factory import get_llm

    result = get_llm("role")
    assert isinstance(result, MagicMock)
    assert mock.call_count == 1
