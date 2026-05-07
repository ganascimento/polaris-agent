from pathlib import Path
from unittest.mock import MagicMock

import pytest

from polaris.infra.audio import model_loader
from polaris.infra.config import get_settings


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "fake-token")
    monkeypatch.setenv("LLM_API_KEY", "fake-key")
    get_settings.cache_clear()
    model_loader._reset_for_tests()
    yield
    get_settings.cache_clear()
    model_loader._reset_for_tests()


def test_get_model_returns_singleton(mocker):
    mock_cls = mocker.patch.object(model_loader, "_load_whisper_model_class")
    mock_cls.return_value = MagicMock(side_effect=lambda *a, **kw: MagicMock(name="model"))
    a = model_loader._get_model()
    b = model_loader._get_model()
    c = model_loader._get_model()
    assert a is b is c
    assert mock_cls.return_value.call_count == 1


def test_get_model_uses_settings_size_and_dir(monkeypatch, mocker, tmp_path):
    monkeypatch.setenv("STT_MODEL_SIZE", "medium")
    monkeypatch.setenv("STT_MODEL_DIR", str(tmp_path))
    get_settings.cache_clear()

    whisper_factory = MagicMock(name="WhisperModel")
    mock_cls = mocker.patch.object(model_loader, "_load_whisper_model_class")
    mock_cls.return_value = whisper_factory

    model_loader._get_model()

    whisper_factory.assert_called_once_with(
        "medium",
        device="cpu",
        compute_type="int8",
        download_root=str(tmp_path),
    )


def test_get_model_logs_loading_only_on_first_call(mocker, caplog):
    whisper_factory = MagicMock(name="WhisperModel", return_value=MagicMock())
    mocker.patch.object(model_loader, "_load_whisper_model_class", return_value=whisper_factory)

    import logging

    from loguru import logger

    handler_id = logger.add(
        lambda msg: caplog.records.append(
            logging.LogRecord(
                name="loguru",
                level=logging.INFO,
                pathname="",
                lineno=0,
                msg=str(msg),
                args=(),
                exc_info=None,
            )
        ),
        level="INFO",
    )
    try:
        caplog.clear()
        model_loader._get_model()
        first_messages = [r.msg for r in caplog.records if "loading faster-whisper" in r.msg]
        assert len(first_messages) == 1

        caplog.clear()
        model_loader._get_model()
        second_messages = [r.msg for r in caplog.records if "loading faster-whisper" in r.msg]
        assert second_messages == []
    finally:
        logger.remove(handler_id)


def test_get_model_default_dir_uses_settings_data_dir(monkeypatch, mocker, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    get_settings.cache_clear()

    whisper_factory = MagicMock(name="WhisperModel", return_value=MagicMock())
    mocker.patch.object(model_loader, "_load_whisper_model_class", return_value=whisper_factory)

    model_loader._get_model()
    expected_dir = str(Path(str(tmp_path)) / "whisper_models")
    whisper_factory.assert_called_once()
    kwargs = whisper_factory.call_args.kwargs
    assert kwargs["download_root"] == expected_dir
