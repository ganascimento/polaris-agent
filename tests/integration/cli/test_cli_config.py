import pytest
from typer.testing import CliRunner

from polaris.entrypoints.cli.main import app
from polaris.infra.db.enums import LLMProvider
from polaris.infra.llm import LLMConfigService
from polaris.users import AuthorizedUserService


def _persist_llm(fake_get_session, key: str = "sk-secretvalue") -> None:
    with fake_get_session() as session:
        LLMConfigService(session).save(LLMProvider.anthropic, "claude-sonnet-4-6", key)
        session.commit()


def test_config_show_all_sections_present(cli_db, monkeypatch):
    _engine, fake = cli_db
    _persist_llm(fake)

    runner = CliRunner()
    result = runner.invoke(app, ["config", "show"])
    assert result.exit_code == 0, result.output
    for header in (
        "[LLM]",
        "[Locale & I18N]",
        "[Storage]",
        "[Logging]",
        "[Budget]",
        "[Auth]",
        "[STT]",
    ):
        assert header in result.output


def test_config_show_does_not_leak_api_key(cli_db):
    engine, fake = cli_db
    _persist_llm(fake, key="sk-secretvalue-1234567890")

    runner = CliRunner()
    result = runner.invoke(app, ["config", "show"])
    assert result.exit_code == 0
    assert "sk-secretvalue-1234567890" not in result.output


def test_config_show_does_not_leak_telegram_token(cli_db, monkeypatch):
    engine, fake = cli_db
    _persist_llm(fake)
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "1234567890:absurd-token-secret")
    from polaris.infra.config import get_settings

    get_settings.cache_clear()

    runner = CliRunner()
    result = runner.invoke(app, ["config", "show"])
    assert result.exit_code == 0
    assert "absurd-token-secret" not in result.output


def test_config_show_auth_source_db_with_sample(cli_db):
    engine, fake = cli_db
    _persist_llm(fake)

    with fake() as session:
        svc = AuthorizedUserService(session)
        svc.add(1234)
        svc.add(5678)
        svc.add(9012)
        svc.add(3456)
        session.commit()

    runner = CliRunner()
    result = runner.invoke(app, ["config", "show"])
    assert result.exit_code == 0
    assert "source: db (4 entries)" in result.output
    assert "1234" in result.output
    assert "5678" in result.output
    assert "9012" in result.output


def test_config_show_auth_source_env(cli_db, monkeypatch):
    engine, fake = cli_db
    _persist_llm(fake)
    monkeypatch.setenv("AUTHORIZED_TELEGRAM_IDS", "100,200")
    from polaris.infra.config import get_settings

    get_settings.cache_clear()

    runner = CliRunner()
    result = runner.invoke(app, ["config", "show"])
    assert result.exit_code == 0
    assert "source: env (2 entries)" in result.output


def test_config_show_auth_no_users(cli_db, monkeypatch):
    engine, fake = cli_db
    _persist_llm(fake)
    monkeypatch.setenv("AUTHORIZED_TELEGRAM_IDS", "")
    from polaris.infra.config import get_settings

    get_settings.cache_clear()

    runner = CliRunner()
    result = runner.invoke(app, ["config", "show"])
    assert result.exit_code == 0
    assert "source: bootstrap (0 entries)" in result.output


def test_config_show_does_not_call_llm(cli_db, monkeypatch):
    engine, fake = cli_db
    _persist_llm(fake)
    spy = pytest.importorskip("unittest.mock").MagicMock()
    monkeypatch.setattr("polaris.entrypoints.cli.config.get_session", fake)
    monkeypatch.setattr("polaris.infra.llm.factory.get_llm", spy)

    runner = CliRunner()
    runner.invoke(app, ["config", "show"])
    spy.assert_not_called()


def test_config_show_does_not_run_migrations(cli_db, monkeypatch):
    engine, fake = cli_db
    _persist_llm(fake)
    spy = pytest.importorskip("unittest.mock").MagicMock()
    monkeypatch.setattr("polaris.infra.db.startup.run_startup_migrations", spy)
    runner = CliRunner()
    runner.invoke(app, ["config", "show"])
    spy.assert_not_called()
