from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import ValidationError

from polaris.infra.config import Settings, get_settings

_ALL_ENVS = (
    "TELEGRAM_BOT_TOKEN",
    "AUTHORIZED_TELEGRAM_IDS",
    "LLM_API_KEY",
    "LLM_PROVIDER",
    "LLM_MONTHLY_BUDGET_USD",
    "STT_MODEL_SIZE",
    "STT_MODEL_DIR",
    "DATA_DIR",
    "TIMEZONE",
    "LOCALE",
    "SKIP_AUTO_MIGRATE",
    "LOG_LEVEL",
)


@pytest.fixture(autouse=True)
def clean_env(monkeypatch, tmp_path):
    for var in _ALL_ENVS:
        monkeypatch.delenv(var, raising=False)
    # pydantic-settings resolves env_file relative to cwd; chdir away from the
    # repo so a developer's local .env doesn't leak into these tests.
    monkeypatch.chdir(tmp_path)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def set_minimum_required(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "fake-token")
    monkeypatch.setenv("LLM_API_KEY", "fake-key")


def test_missing_telegram_bot_token_raises(monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "fake-key")
    with pytest.raises(ValidationError):
        Settings()


def test_missing_llm_api_key_raises(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "fake-token")
    with pytest.raises(ValidationError):
        Settings()


def test_authorized_ids_empty_csv(monkeypatch):
    set_minimum_required(monkeypatch)
    monkeypatch.setenv("AUTHORIZED_TELEGRAM_IDS", "")
    assert Settings().authorized_telegram_ids == []


def test_authorized_ids_simple_csv(monkeypatch):
    set_minimum_required(monkeypatch)
    monkeypatch.setenv("AUTHORIZED_TELEGRAM_IDS", "123,456")
    assert Settings().authorized_telegram_ids == [123, 456]


def test_authorized_ids_strips_whitespace(monkeypatch):
    set_minimum_required(monkeypatch)
    monkeypatch.setenv("AUTHORIZED_TELEGRAM_IDS", " 123 , 456 ")
    assert Settings().authorized_telegram_ids == [123, 456]


def test_llm_provider_default_anthropic(monkeypatch):
    set_minimum_required(monkeypatch)
    assert Settings().llm_provider == "anthropic"


def test_llm_provider_invalid_raises(monkeypatch):
    set_minimum_required(monkeypatch)
    monkeypatch.setenv("LLM_PROVIDER", "foo")
    with pytest.raises(ValidationError):
        Settings()


def test_locale_default_pt_br(monkeypatch):
    set_minimum_required(monkeypatch)
    assert Settings().locale == "pt-BR"


def test_locale_invalid_raises(monkeypatch):
    set_minimum_required(monkeypatch)
    monkeypatch.setenv("LOCALE", "fr-FR")
    with pytest.raises(ValidationError):
        Settings()


def test_llm_monthly_budget_default_5(monkeypatch):
    set_minimum_required(monkeypatch)
    assert Settings().llm_monthly_budget_usd == Decimal("5")


def test_llm_monthly_budget_zero_disables_gate(monkeypatch):
    set_minimum_required(monkeypatch)
    monkeypatch.setenv("LLM_MONTHLY_BUDGET_USD", "0")
    assert Settings().llm_monthly_budget_usd == Decimal("0")


def test_llm_monthly_budget_negative_raises(monkeypatch):
    set_minimum_required(monkeypatch)
    monkeypatch.setenv("LLM_MONTHLY_BUDGET_USD", "-1")
    with pytest.raises(ValidationError):
        Settings()


@pytest.mark.parametrize("value", ["true", "1", "yes", "True", "YES"])
def test_skip_auto_migrate_truthy_strings(monkeypatch, value):
    set_minimum_required(monkeypatch)
    monkeypatch.setenv("SKIP_AUTO_MIGRATE", value)
    assert Settings().skip_auto_migrate is True


@pytest.mark.parametrize("value", ["false", "0", "no", "False", ""])
def test_skip_auto_migrate_falsy_strings(monkeypatch, value):
    set_minimum_required(monkeypatch)
    monkeypatch.setenv("SKIP_AUTO_MIGRATE", value)
    assert Settings().skip_auto_migrate is False


def test_data_dir_default(monkeypatch):
    set_minimum_required(monkeypatch)
    assert Settings().data_dir == Path("/data")


def test_data_dir_from_env(monkeypatch):
    set_minimum_required(monkeypatch)
    monkeypatch.setenv("DATA_DIR", "/tmp/x")
    assert Settings().data_dir == Path("/tmp/x")


def test_stt_model_size_default_small(monkeypatch):
    set_minimum_required(monkeypatch)
    assert Settings().stt_model_size == "small"


def test_stt_model_size_invalid_raises(monkeypatch):
    set_minimum_required(monkeypatch)
    monkeypatch.setenv("STT_MODEL_SIZE", "huge")
    with pytest.raises(ValidationError):
        Settings()


def test_stt_model_dir_default(monkeypatch):
    set_minimum_required(monkeypatch)
    assert Settings().stt_model_dir == Path("/data/whisper_models")


def test_stt_model_dir_from_env(monkeypatch):
    set_minimum_required(monkeypatch)
    monkeypatch.setenv("STT_MODEL_DIR", "/tmp/whisper")
    assert Settings().stt_model_dir == Path("/tmp/whisper")


def test_log_level_default_info(monkeypatch):
    set_minimum_required(monkeypatch)
    assert Settings().log_level == "INFO"


def test_log_level_invalid_raises(monkeypatch):
    set_minimum_required(monkeypatch)
    monkeypatch.setenv("LOG_LEVEL", "TRACE")
    with pytest.raises(ValidationError):
        Settings()


def test_get_settings_is_memoized(monkeypatch):
    set_minimum_required(monkeypatch)
    first = get_settings()
    second = get_settings()
    assert first is second
