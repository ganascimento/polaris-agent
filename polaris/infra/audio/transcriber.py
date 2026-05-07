from __future__ import annotations

import math
from pathlib import Path

from loguru import logger

from polaris.infra.audio.exceptions import (
    AudioBackendUnavailableError,
    AudioFileNotFoundError,
    AudioTranscriptionFailedError,
)
from polaris.infra.audio.model_loader import _get_model
from polaris.infra.audio.schemas import Transcription


def _segment_confidence(avg_logprob: float | None) -> float:
    if avg_logprob is None:
        return 0.0
    value = math.exp(avg_logprob)
    if value < 0.0:
        return 0.0
    if value > 1.0:
        return 1.0
    return value


def transcribe(path: Path, *, language: str | None = None) -> Transcription:
    if not path.exists():
        raise AudioFileNotFoundError(str(path))

    try:
        model = _get_model()
        segments_iter, info = model.transcribe(str(path), language=language, beam_size=5)
        segments = list(segments_iter)
    except AudioBackendUnavailableError:
        # Setup/admin issue — let the caller surface a different message than
        # for a corrupted audio file.
        logger.error("audio backend unavailable: faster-whisper not installed")
        raise
    except Exception as exc:
        logger.error("audio transcription failed file={}", path.name)
        raise AudioTranscriptionFailedError(str(path)) from exc

    text_parts: list[str] = []
    weighted_confidence = 0.0
    total_weight = 0.0
    for segment in segments:
        chunk = (segment.text or "").strip()
        if chunk:
            text_parts.append(chunk)
        duration = max(0.0, float(segment.end) - float(segment.start))
        weight = duration if duration > 0 else 1.0
        weighted_confidence += _segment_confidence(segment.avg_logprob) * weight
        total_weight += weight

    confidence = weighted_confidence / total_weight if total_weight > 0 else 0.0

    detected_language = getattr(info, "language", language or "")
    duration_seconds = float(getattr(info, "duration", 0.0) or 0.0)

    text = " ".join(text_parts)
    logger.info(
        "audio transcribed duration={:.2f}s lang={} confidence={:.2f} text={!r}",
        duration_seconds,
        detected_language,
        confidence,
        text,
    )

    return Transcription(
        text=text,
        language=detected_language,
        confidence=round(confidence, 4),
        duration_seconds=duration_seconds,
    )
