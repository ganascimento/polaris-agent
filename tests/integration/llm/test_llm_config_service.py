from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from sqlalchemy import func, select

from polaris.infra.config import get_settings
from polaris.infra.db.enums import LLMProvider
from polaris.infra.db.models.llm_config import LLMConfigModel
from polaris.infra.llm import LLMConfigRepository, LLMConfigService
from polaris.infra.llm.domain.llm_config import LLMConfig


@pytest.fixture(autouse=True)
def _clear_settings_cache():
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def _now() -> datetime:
    return datetime.now(UTC)


def test_load_or_default_returns_persisted_when_present(integration_db_session):
    repo = LLMConfigRepository(integration_db_session)
    repo.save(
        LLMConfig(
            id=1,
            provider=LLMProvider.anthropic,
            model="claude-sonnet-4-6",
            api_key="persisted",
            updated_at=_now(),
        )
    )
    integration_db_session.flush()

    cfg = LLMConfigService(integration_db_session).load_or_default()
    assert cfg.api_key == "persisted"


def test_load_or_default_persists_from_env_when_db_empty(integration_db_session, monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "fake")
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.setenv("LLM_API_KEY", "sk-fake-from-env")
    get_settings.cache_clear()

    cfg = LLMConfigService(integration_db_session).load_or_default()
    assert cfg.provider == LLMProvider.openai
    assert cfg.model == "gpt-4o-mini"
    assert cfg.api_key == "sk-fake-from-env"

    integration_db_session.flush()
    persisted = LLMConfigRepository(integration_db_session).load()
    assert persisted is not None
    assert persisted.provider == LLMProvider.openai


def test_load_or_default_idempotent(integration_db_session, monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "fake")
    monkeypatch.setenv("LLM_PROVIDER", "anthropic")
    monkeypatch.setenv("LLM_API_KEY", "sk-fake")
    get_settings.cache_clear()

    service = LLMConfigService(integration_db_session)
    a = service.load_or_default()
    integration_db_session.flush()
    b = service.load_or_default()
    integration_db_session.flush()

    count = integration_db_session.scalar(select(func.count()).select_from(LLMConfigModel))
    assert count == 1
    assert a.provider == b.provider
    assert a.api_key == b.api_key


def test_save_overwrites_existing(integration_db_session):
    service = LLMConfigService(integration_db_session)
    service.save(LLMProvider.anthropic, "claude-sonnet-4-6", "k1")
    integration_db_session.flush()
    service.save(LLMProvider.gemini, "gemini-2.5-flash", "k2")
    integration_db_session.flush()

    loaded = LLMConfigRepository(integration_db_session).load()
    assert loaded.provider == LLMProvider.gemini
    assert loaded.api_key == "k2"


def test_save_does_not_commit(integration_db_session, monkeypatch):
    spy = MagicMock()
    monkeypatch.setattr(integration_db_session, "commit", spy)

    LLMConfigService(integration_db_session).save(LLMProvider.anthropic, "claude-sonnet-4-6", "k")
    assert spy.call_count == 0


def test_service_does_not_import_model():
    content = Path("polaris/infra/llm/service.py").read_text()
    assert "LLMConfigModel" not in content
    assert "polaris.infra.db.models" not in content
