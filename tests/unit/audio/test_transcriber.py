import math
from dataclasses import dataclass
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from polaris.infra.audio import (
    AudioFileNotFoundError,
    AudioTranscriptionFailedError,
    Transcription,
    model_loader,
    transcriber,
)


@dataclass
class FakeSegment:
    text: str
    start: float
    end: float
    avg_logprob: float | None


@dataclass
class FakeInfo:
    language: str
    duration: float


@pytest.fixture(autouse=True)
def _reset_singleton(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "fake-token")
    monkeypatch.setenv("LLM_API_KEY", "fake-key")
    from polaris.infra.config import get_settings

    get_settings.cache_clear()
    model_loader._reset_for_tests()
    yield
    get_settings.cache_clear()
    model_loader._reset_for_tests()


@pytest.fixture
def audio_file(tmp_path) -> Path:
    p = tmp_path / "voice.oga"
    p.write_bytes(b"fake-audio-bytes")
    return p


def _patch_model(mocker, segments, info):
    fake_model = MagicMock()
    fake_model.transcribe.return_value = (iter(segments), info)
    mocker.patch("polaris.infra.audio.transcriber._get_model", return_value=fake_model)
    return fake_model


def test_transcribe_returns_transcription_with_text_confidence_language_duration(
    mocker, audio_file
):
    segments = [FakeSegment(text=" oi ", start=0.0, end=2.0, avg_logprob=-0.1)]
    info = FakeInfo(language="pt", duration=2.0)
    _patch_model(mocker, segments, info)

    result = transcriber.transcribe(audio_file)

    assert isinstance(result, Transcription)
    assert result.text == "oi"
    assert result.language == "pt"
    assert result.duration_seconds == 2.0
    assert result.confidence == pytest.approx(math.exp(-0.1), rel=1e-3)


def test_transcribe_aggregates_multiple_segments(mocker, audio_file):
    segments = [
        FakeSegment(text="olá", start=0.0, end=1.0, avg_logprob=-0.2),
        FakeSegment(text="mundo", start=1.0, end=4.0, avg_logprob=-0.4),
    ]
    info = FakeInfo(language="pt", duration=4.0)
    _patch_model(mocker, segments, info)

    result = transcriber.transcribe(audio_file)

    assert result.text == "olá mundo"
    expected_confidence = (math.exp(-0.2) * 1.0 + math.exp(-0.4) * 3.0) / 4.0
    assert result.confidence == pytest.approx(expected_confidence, rel=1e-3)


def test_transcribe_raises_audio_file_not_found_when_path_missing(mocker, tmp_path):
    spy = mocker.patch("polaris.infra.audio.transcriber._get_model")
    with pytest.raises(AudioFileNotFoundError):
        transcriber.transcribe(tmp_path / "nope.oga")
    spy.assert_not_called()


def test_transcribe_wraps_model_exception_as_transcription_failed(mocker, audio_file):
    fake_model = MagicMock()
    fake_model.transcribe.side_effect = RuntimeError("invalid format")
    mocker.patch("polaris.infra.audio.transcriber._get_model", return_value=fake_model)

    with pytest.raises(AudioTranscriptionFailedError) as exc_info:
        transcriber.transcribe(audio_file)
    assert isinstance(exc_info.value.__cause__, RuntimeError)


def test_transcribe_handles_segments_without_avg_logprob(mocker, audio_file):
    segments = [FakeSegment(text="oi", start=0.0, end=2.0, avg_logprob=None)]
    info = FakeInfo(language="pt", duration=2.0)
    _patch_model(mocker, segments, info)

    result = transcriber.transcribe(audio_file)
    assert result.confidence == 0.0


def test_transcribe_with_explicit_language_passes_through(mocker, audio_file):
    segments = [FakeSegment(text="oi", start=0.0, end=1.0, avg_logprob=-0.1)]
    info = FakeInfo(language="pt", duration=1.0)
    fake_model = _patch_model(mocker, segments, info)

    transcriber.transcribe(audio_file, language="pt")

    fake_model.transcribe.assert_called_once()
    args, kwargs = fake_model.transcribe.call_args
    assert kwargs.get("language") == "pt"


def test_transcribe_logs_text_content(mocker, audio_file, caplog):
    segments = [FakeSegment(text="comprei pão na padaria", start=0.0, end=2.0, avg_logprob=-0.1)]
    info = FakeInfo(language="pt", duration=2.0)
    _patch_model(mocker, segments, info)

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
        level="DEBUG",
    )
    try:
        caplog.clear()
        transcriber.transcribe(audio_file)
        assert any("comprei pão na padaria" in record.msg for record in caplog.records)
    finally:
        logger.remove(handler_id)
