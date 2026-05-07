import pytest
from pydantic import ValidationError

from polaris.infra.audio import Transcription


def test_transcription_valid():
    t = Transcription(text="oi", language="pt", confidence=0.9, duration_seconds=2.0)
    assert t.text == "oi"
    assert t.language == "pt"
    assert t.confidence == 0.9
    assert t.duration_seconds == 2.0


def test_transcription_confidence_above_one_raises():
    with pytest.raises(ValidationError):
        Transcription(text="x", language="pt", confidence=1.5, duration_seconds=1.0)


def test_transcription_confidence_negative_raises():
    with pytest.raises(ValidationError):
        Transcription(text="x", language="pt", confidence=-0.1, duration_seconds=1.0)


def test_transcription_duration_negative_raises():
    with pytest.raises(ValidationError):
        Transcription(text="x", language="pt", confidence=0.5, duration_seconds=-1.0)


def test_transcription_is_frozen():
    t = Transcription(text="oi", language="pt", confidence=0.9, duration_seconds=2.0)
    with pytest.raises(ValidationError):
        t.text = "tchau"
