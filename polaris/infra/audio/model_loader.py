from __future__ import annotations

from threading import Lock
from typing import Any

from loguru import logger

from polaris.infra.audio.exceptions import AudioBackendUnavailableError
from polaris.infra.config import get_settings

_MODEL: Any = None
_MODEL_LOCK = Lock()


def _load_whisper_model_class() -> Any:
    try:
        from faster_whisper import WhisperModel
    except ImportError as exc:
        raise AudioBackendUnavailableError(
            "faster-whisper is not installed; install dev deps with "
            "`pip install -e .[dev]` (or `pip install faster-whisper`)"
        ) from exc

    return WhisperModel


def _get_model() -> Any:
    global _MODEL
    if _MODEL is not None:
        return _MODEL

    with _MODEL_LOCK:
        if _MODEL is not None:
            return _MODEL

        settings = get_settings()
        download_root = str(settings.stt_model_dir)
        logger.info(
            "loading faster-whisper model size={} dir={}",
            settings.stt_model_size,
            download_root,
        )
        whisper_cls = _load_whisper_model_class()
        _MODEL = whisper_cls(
            settings.stt_model_size,
            device="cpu",
            compute_type="int8",
            download_root=download_root,
        )
        return _MODEL


def _reset_for_tests() -> None:
    global _MODEL
    _MODEL = None
