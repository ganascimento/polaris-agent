"""Persistence tests for `LocaleConfigService` and `LocaleConfigRepository`.

Phase 1 (TDD red phase): exercise the eventual contract described in
`.specs/features/42_i18n_locale/spec.md` — bootstrap from `Settings.locale`
when the DB is empty, persist via upsert, validate against `SUPPORTED_LOCALES`,
and the `current_static()` owns_session pattern.
"""

from __future__ import annotations

import time
from datetime import UTC, datetime

import pytest
from sqlalchemy import func, select

from polaris.infra.config import get_settings
from polaris.infra.db.models.locale_config import LocaleConfigModel
from polaris.infra.i18n.domain.locale_config import LocaleConfig
from polaris.infra.i18n.repository import LocaleConfigRepository
from polaris.infra.i18n.service import LocaleConfigService


@pytest.fixture(autouse=True)
def _clear_settings_cache():
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def _now() -> datetime:
    return datetime.now(UTC)


def test_locale_service_bootstraps_from_env(integration_db_session, monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "fake")
    monkeypatch.setenv("LLM_API_KEY", "fake")
    monkeypatch.setenv("LOCALE", "en-US")
    get_settings.cache_clear()

    service = LocaleConfigService(integration_db_session)
    assert service.current() == "en-US"

    integration_db_session.flush()
    persisted = LocaleConfigRepository(integration_db_session).load()
    assert persisted is not None
    assert persisted.locale == "en-US"


def test_locale_service_persists_set(integration_db_session, monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "fake")
    monkeypatch.setenv("LLM_API_KEY", "fake")
    get_settings.cache_clear()

    service = LocaleConfigService(integration_db_session)
    service.set("en-US")
    integration_db_session.flush()

    # Fresh service instance should read the persisted value.
    assert LocaleConfigService(integration_db_session).current() == "en-US"


def test_locale_service_set_rejects_unsupported(integration_db_session):
    service = LocaleConfigService(integration_db_session)
    with pytest.raises(ValueError):
        service.set("fr-FR")


def test_locale_repository_save_upserts(integration_db_session):
    repo = LocaleConfigRepository(integration_db_session)

    repo.save(LocaleConfig(locale="pt-BR", updated_at=_now()))
    integration_db_session.flush()

    # Force a measurable timestamp gap so the second save is monotonically newer.
    time.sleep(0.01)
    repo.save(LocaleConfig(locale="en-US", updated_at=_now()))
    integration_db_session.flush()

    count = integration_db_session.scalar(select(func.count()).select_from(LocaleConfigModel))
    assert count == 1

    loaded = repo.load()
    assert loaded is not None
    assert loaded.locale == "en-US"


def test_locale_service_load_or_default_returns_existing(integration_db_session, monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "fake")
    monkeypatch.setenv("LLM_API_KEY", "fake")
    monkeypatch.setenv("LOCALE", "pt-BR")
    get_settings.cache_clear()

    repo = LocaleConfigRepository(integration_db_session)
    repo.save(LocaleConfig(locale="en-US", updated_at=_now()))
    integration_db_session.flush()

    cfg = LocaleConfigService(integration_db_session).load_or_default()
    # Existing row wins over env bootstrap.
    assert cfg.locale == "en-US"


def test_locale_service_current_static_opens_own_session(cli_db, monkeypatch):
    """`current_static()` opens its own session via `get_session`, commits the
    bootstrap and returns the active locale string. Uses `cli_db` so we get
    a fresh DB plus the patched `get_session`.
    """
    engine, fake_get_session = cli_db
    monkeypatch.setenv("LOCALE", "pt-BR")
    get_settings.cache_clear()

    value = LocaleConfigService.current_static()
    assert value == "pt-BR"

    with fake_get_session() as session:
        persisted = LocaleConfigRepository(session).load()
    assert persisted is not None
    assert persisted.locale == "pt-BR"
