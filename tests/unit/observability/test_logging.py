import time

import pytest
from loguru import logger

from polaris.infra.config import get_settings
from polaris.infra.observability.logging import configure_logging

_ALL_ENVS = (
    "TELEGRAM_BOT_TOKEN",
    "AUTHORIZED_TELEGRAM_IDS",
    "LLM_API_KEY",
    "LLM_PROVIDER",
    "LLM_MONTHLY_BUDGET_USD",
    "STT_MODEL_SIZE",
    "DATA_DIR",
    "TIMEZONE",
    "LOCALE",
    "SKIP_AUTO_MIGRATE",
    "LOG_LEVEL",
)


@pytest.fixture
def isolated_data_dir(tmp_path, monkeypatch):
    for var in _ALL_ENVS:
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "fake")
    monkeypatch.setenv("LLM_API_KEY", "fake")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    get_settings.cache_clear()
    yield tmp_path
    get_settings.cache_clear()
    logger.remove()


def _read_log(path):
    logger.complete()
    time.sleep(0.05)
    return path.read_text(encoding="utf-8")


def test_configure_creates_logs_dir(isolated_data_dir):
    configure_logging()
    assert (isolated_data_dir / "logs").is_dir()


def test_log_redaction_applied(isolated_data_dir):
    configure_logging()
    secret = "12345678:ABCDEFGHIJabcdefghijABCDEFGHIJABCDEF"
    logger.info("token={} logged", secret)
    log_path = isolated_data_dir / "logs" / "polaris.log"
    contents = _read_log(log_path)
    assert secret not in contents
    assert "***REDACTED-TELEGRAM-TOKEN***" in contents


def test_idempotent_configure(isolated_data_dir):
    configure_logging()
    configure_logging()
    logger.info("unique-marker-XYZ")
    log_path = isolated_data_dir / "logs" / "polaris.log"
    contents = _read_log(log_path)
    assert contents.count("unique-marker-XYZ") == 1


def test_respects_log_level(isolated_data_dir, monkeypatch):
    monkeypatch.setenv("LOG_LEVEL", "WARNING")
    get_settings.cache_clear()
    configure_logging()
    logger.info("hidden-info")
    logger.warning("visible-warn")
    log_path = isolated_data_dir / "logs" / "polaris.log"
    contents = _read_log(log_path)
    assert "hidden-info" not in contents
    assert "visible-warn" in contents


def test_emits_self_log_on_configure(isolated_data_dir):
    configure_logging()
    log_path = isolated_data_dir / "logs" / "polaris.log"
    contents = _read_log(log_path)
    assert "logging configured" in contents
