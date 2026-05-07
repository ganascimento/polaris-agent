from datetime import date
from decimal import Decimal

from typer.testing import CliRunner

from polaris.entrypoints.cli.main import app
from polaris.infra.db.enums import LLMProvider
from polaris.infra.llm import (
    BudgetExceededError,
    LLMConfigService,
    StructuredOutputError,
)


def _persist(fake_get_session, provider: LLMProvider, model: str, api_key: str) -> None:
    with fake_get_session() as session:
        LLMConfigService(session).save(provider, model, api_key)
        session.commit()


def test_llm_show_known_pricing(cli_db):
    engine, fake = cli_db
    _persist(fake, LLMProvider.anthropic, "claude-sonnet-4-6", "sk-ant-1234567890")

    runner = CliRunner()
    result = runner.invoke(app, ["llm", "show"])
    assert result.exit_code == 0, result.output
    assert "provider: anthropic" in result.output
    assert "model: claude-sonnet-4-6" in result.output
    assert "api_key: set" in result.output
    assert "...7890" in result.output
    assert "pricing: known" in result.output


def test_llm_show_unknown_pricing_warns(cli_db):
    engine, fake = cli_db
    _persist(fake, LLMProvider.openai, "gpt-99", "sk-fake-1234")

    runner = CliRunner()
    result = runner.invoke(app, ["llm", "show"])
    assert result.exit_code == 0, result.output
    assert "pricing: unknown" in result.output


def test_llm_show_loads_default_when_db_empty(cli_db, monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.setenv("LLM_API_KEY", "sk-test-1234")
    from polaris.infra.config import get_settings

    get_settings.cache_clear()

    runner = CliRunner()
    result = runner.invoke(app, ["llm", "show"])
    assert result.exit_code == 0, result.output
    assert "provider: openai" in result.output
    assert "model: gpt-4o-mini" in result.output


def test_set_provider_changes_model_to_default(cli_db):
    engine, fake = cli_db
    _persist(fake, LLMProvider.openai, "gpt-4o-mini", "sk-x-1234")

    runner = CliRunner()
    result = runner.invoke(app, ["llm", "set-provider", "anthropic"])
    assert result.exit_code == 0, result.output
    assert "provider switched to anthropic" in result.output
    assert "claude-sonnet-4-6" in result.output

    with fake() as session:
        cfg = LLMConfigService(session).load_or_default()
    assert cfg.provider == LLMProvider.anthropic
    assert cfg.model == "claude-sonnet-4-6"


def test_set_provider_same_no_op(cli_db):
    engine, fake = cli_db
    _persist(fake, LLMProvider.anthropic, "claude-sonnet-4-6", "sk-ant-1234")

    runner = CliRunner()
    result = runner.invoke(app, ["llm", "set-provider", "anthropic"])
    assert result.exit_code == 0
    assert "already set to anthropic" in result.output


def test_set_provider_invalid(cli_db):
    runner = CliRunner()
    result = runner.invoke(app, ["llm", "set-provider", "mistral"])
    assert result.exit_code != 0


def test_set_model_known(cli_db):
    engine, fake = cli_db
    _persist(fake, LLMProvider.openai, "gpt-4o-mini", "sk-x-1234")

    runner = CliRunner()
    result = runner.invoke(app, ["llm", "set-model", "gpt-4o"])
    assert result.exit_code == 0, result.output
    assert "model set to gpt-4o" in result.output
    assert "warning" not in result.output


def test_set_model_unknown_warns(cli_db):
    engine, fake = cli_db
    _persist(fake, LLMProvider.openai, "gpt-4o-mini", "sk-x-1234")

    runner = CliRunner()
    result = runner.invoke(app, ["llm", "set-model", "gpt-99"])
    assert result.exit_code == 0, result.output
    assert "warning: not in pricing table" in result.output


def test_set_model_persists(cli_db):
    engine, fake = cli_db
    _persist(fake, LLMProvider.openai, "gpt-4o-mini", "sk-x-1234")

    runner = CliRunner()
    runner.invoke(app, ["llm", "set-model", "gpt-4o"])

    with fake() as session:
        cfg = LLMConfigService(session).load_or_default()
    assert cfg.model == "gpt-4o"


def test_set_key_via_input(cli_db):
    engine, fake = cli_db
    _persist(fake, LLMProvider.anthropic, "claude-sonnet-4-6", "sk-old-123")

    runner = CliRunner()
    result = runner.invoke(
        app,
        ["llm", "set-key"],
        input="sk-newkey-1234567890\nsk-newkey-1234567890\n",
    )
    assert result.exit_code == 0, result.output
    assert "...7890" in result.output
    assert "sk-newkey-1234567890" not in result.output


def test_set_key_persists(cli_db):
    engine, fake = cli_db
    _persist(fake, LLMProvider.anthropic, "claude-sonnet-4-6", "sk-old-1234")

    runner = CliRunner()
    runner.invoke(
        app,
        ["llm", "set-key"],
        input="sk-newkey-1234567890\nsk-newkey-1234567890\n",
    )

    with fake() as session:
        cfg = LLMConfigService(session).load_or_default()
    assert cfg.api_key == "sk-newkey-1234567890"


def test_set_key_does_not_log_value(cli_db):
    engine, fake = cli_db
    _persist(fake, LLMProvider.anthropic, "claude-sonnet-4-6", "sk-old-1234")

    runner = CliRunner()
    result = runner.invoke(
        app,
        ["llm", "set-key"],
        input="sk-newkey-uniquetoken-9876\nsk-newkey-uniquetoken-9876\n",
    )
    assert result.exit_code == 0
    assert "sk-newkey-uniquetoken-9876" not in result.output


def test_llm_test_success_path(cli_db, monkeypatch):
    engine, fake = cli_db
    _persist(fake, LLMProvider.anthropic, "claude-sonnet-4-6", "sk-ant-1234")

    from polaris.entrypoints.cli import llm as llm_cli

    fake_reply = llm_cli._MinimalReply(ok=True, greeting="hello")
    monkeypatch.setattr("polaris.infra.llm.structured_output", lambda *a, **k: fake_reply)

    runner = CliRunner()
    result = runner.invoke(app, ["llm", "test"])
    assert result.exit_code == 0, result.output
    assert "llm test ok" in result.output
    assert "greeting=hello" in result.output
    assert "latency=" in result.output


def test_llm_test_budget_exceeded(cli_db, monkeypatch):
    engine, fake = cli_db
    _persist(fake, LLMProvider.anthropic, "claude-sonnet-4-6", "sk-ant-1234")

    err = BudgetExceededError(
        current_spend=Decimal("6"),
        budget=Decimal("5"),
        month=date(2026, 4, 1),
        reset_date=date(2026, 5, 1),
    )

    def boom(*a, **k):
        raise err

    monkeypatch.setattr("polaris.infra.llm.structured_output", boom)

    runner = CliRunner()
    result = runner.invoke(app, ["llm", "test"])
    assert result.exit_code == 1
    assert "budget exceeded" in result.output
    assert "6" in result.output
    assert "5" in result.output


def test_llm_test_structured_output_error(cli_db, monkeypatch):
    engine, fake = cli_db
    _persist(fake, LLMProvider.anthropic, "claude-sonnet-4-6", "sk-ant-1234")

    from polaris.entrypoints.cli.llm import _MinimalReply

    err = StructuredOutputError(
        "fail", attempts=3, last_error=ValueError("bad json"), schema=_MinimalReply
    )

    def boom(*a, **k):
        raise err

    monkeypatch.setattr("polaris.infra.llm.structured_output", boom)

    runner = CliRunner()
    result = runner.invoke(app, ["llm", "test"])
    assert result.exit_code == 1
    assert "structured output validation" in result.output
    assert "bad json" in result.output


def test_llm_test_other_failure(cli_db, monkeypatch):
    engine, fake = cli_db
    _persist(fake, LLMProvider.anthropic, "claude-sonnet-4-6", "sk-ant-1234")

    def boom(*a, **k):
        raise RuntimeError("dns fail")

    monkeypatch.setattr("polaris.infra.llm.structured_output", boom)

    runner = CliRunner()
    result = runner.invoke(app, ["llm", "test"])
    assert result.exit_code == 1
    assert "RuntimeError" in result.output
    assert "dns fail" in result.output
