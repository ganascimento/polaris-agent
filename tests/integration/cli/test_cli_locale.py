"""End-to-end CLI tests for `polaris locale show` / `polaris locale set`.

Phase 1 (TDD red phase): exercise the eventual contract described in
`.specs/features/42_i18n_locale/spec.md`. The `locale_app` Typer app is
not (yet) registered in `polaris.entrypoints.cli.main.app`; tests dispatch against
`locale_app` directly via `CliRunner`.
"""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest
from typer.testing import CliRunner

from polaris.entrypoints.cli.locale import locale_app
from polaris.infra.config import get_settings
from polaris.infra.i18n.domain.locale_config import LocaleConfig
from polaris.infra.i18n.repository import LocaleConfigRepository
from polaris.infra.i18n.service import LocaleConfigService


@pytest.fixture(autouse=True)
def _patch_locale_get_session(cli_db, monkeypatch):
    """Re-target `get_session` inside `polaris.entrypoints.cli.locale` to the fresh cli_db.

    The `cli_db` fixture already patches sibling CLI modules; we only need to
    extend it to the locale module without changing the shared fixture.
    """
    _, fake_get_session = cli_db
    # The Phase 2 implementation will import `get_session` at module load time
    # in `polaris.entrypoints.cli.locale`; patch defensively so the test works once the
    # production code is filled in. `raising=False` keeps Phase 1 (where the
    # symbol does not yet exist on the module) collectable.
    monkeypatch.setattr(
        "polaris.entrypoints.cli.locale.get_session", fake_get_session, raising=False
    )
    yield


def test_cli_locale_show_default(cli_db, monkeypatch):
    monkeypatch.delenv("LOCALE", raising=False)
    get_settings.cache_clear()

    runner = CliRunner()
    result = runner.invoke(locale_app, ["show"])
    assert result.exit_code == 0, result.output
    # DB empty + env empty (or default 'pt-BR' kicks in via Settings default).
    # Spec accepts either '(source: env)' or '(source: default)' depending on
    # whether `env_ignore_empty` resolves to the Settings default.
    assert "locale: pt-BR" in result.output
    assert "(source: " in result.output


def test_cli_locale_show_after_env(cli_db, monkeypatch):
    monkeypatch.setenv("LOCALE", "en-US")
    get_settings.cache_clear()

    runner = CliRunner()
    result = runner.invoke(locale_app, ["show"])
    assert result.exit_code == 0, result.output
    assert "locale: en-US" in result.output
    assert "(source: env)" in result.output


def test_cli_locale_show_after_set(cli_db, monkeypatch):
    engine, fake_get_session = cli_db
    monkeypatch.delenv("LOCALE", raising=False)
    get_settings.cache_clear()

    # Pre-populate DB via the service so `show` reports `(source: db)`.
    runner = CliRunner()
    set_result = runner.invoke(locale_app, ["set", "en-US"])
    assert set_result.exit_code == 0, set_result.output

    show_result = runner.invoke(locale_app, ["show"])
    assert show_result.exit_code == 0, show_result.output
    assert "locale: en-US" in show_result.output
    assert "(source: db)" in show_result.output


def test_cli_locale_set_pt_br(cli_db):
    runner = CliRunner()
    result = runner.invoke(locale_app, ["set", "pt-BR"])
    assert result.exit_code == 0, result.output
    assert "Locale set to pt-BR." in result.output

    engine, fake_get_session = cli_db
    with fake_get_session() as session:
        persisted = LocaleConfigRepository(session).load()
    assert persisted is not None
    assert persisted.locale == "pt-BR"


def test_cli_locale_set_en_us(cli_db):
    runner = CliRunner()
    result = runner.invoke(locale_app, ["set", "en-US"])
    assert result.exit_code == 0, result.output
    assert "Locale set to en-US." in result.output

    engine, fake_get_session = cli_db
    with fake_get_session() as session:
        persisted = LocaleConfigRepository(session).load()
    assert persisted is not None
    assert persisted.locale == "en-US"


def test_cli_locale_set_invalid(cli_db):
    runner = CliRunner()
    result = runner.invoke(locale_app, ["set", "fr-FR"])
    assert result.exit_code != 0
    combined = result.output + (result.stderr if hasattr(result, "stderr") else "")
    assert "fr-FR" in combined or "Unsupported" in combined
    # Surfacing the supported set helps the operator recover.
    assert "pt-BR" in combined
    assert "en-US" in combined


def test_cli_locale_does_not_run_migrations(cli_db, monkeypatch):
    """Admin subcommand must NOT trigger startup migrations (notes feature 15)."""
    spy = MagicMock()
    monkeypatch.setattr("polaris.infra.db.startup.run_startup_migrations", spy)

    runner = CliRunner()
    runner.invoke(locale_app, ["show"])
    runner.invoke(locale_app, ["set", "pt-BR"])

    assert spy.call_count == 0


def test_cli_locale_set_persists_via_service(cli_db):
    """Cross-check that the persisted entity matches what the service returns."""
    runner = CliRunner()
    runner.invoke(locale_app, ["set", "en-US"])

    engine, fake_get_session = cli_db
    with fake_get_session() as session:
        cfg = LocaleConfigService(session).load_or_default()
    assert isinstance(cfg, LocaleConfig)
    assert cfg.locale == "en-US"
