from pathlib import Path

from polaris.infra.config import get_settings


def test_current_log_path_uses_data_dir(monkeypatch):
    monkeypatch.setenv("DATA_DIR", "/tmp/polaris-cli-logs")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "x")
    monkeypatch.setenv("LLM_API_KEY", "x")
    get_settings.cache_clear()
    try:
        from polaris.infra.observability import current_log_path

        assert current_log_path() == Path("/tmp/polaris-cli-logs/logs/polaris.log")
    finally:
        get_settings.cache_clear()


def test_current_log_path_does_not_create_dir(monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "x")
    monkeypatch.setenv("LLM_API_KEY", "x")
    get_settings.cache_clear()
    try:
        from polaris.infra.observability import current_log_path

        path = current_log_path()
        assert path == tmp_path / "logs" / "polaris.log"
        assert not (tmp_path / "logs").exists()
    finally:
        get_settings.cache_clear()
