from datetime import UTC, datetime, timedelta
from decimal import Decimal
from unittest.mock import MagicMock

from sqlalchemy import delete
from typer.testing import CliRunner

from polaris.entrypoints.cli.main import app
from polaris.infra.db.enums import LLMProvider
from polaris.infra.db.models.llm_usage import LLMUsageModel


def _seed(
    session,
    *,
    role: str = "orchestrator",
    model: str = "claude-sonnet-4-6",
    cost: Decimal = Decimal("0.10"),
    ts: datetime | None = None,
    error: str | None = None,
    in_tokens: int = 100,
    out_tokens: int = 200,
):
    session.add(
        LLMUsageModel(
            timestamp=ts or datetime.now(UTC),
            function_role=role,
            provider=LLMProvider.anthropic,
            model=model,
            input_tokens=in_tokens,
            output_tokens=out_tokens,
            latency_ms=100,
            cost_estimate=cost,
            error=error,
        )
    )
    session.commit()


def _clean(fake_get_session):
    with fake_get_session() as s:
        s.execute(delete(LLMUsageModel))
        s.commit()


def test_stats_default_empty_db_shows_zeros(cli_db):
    _, fake_get_session = cli_db
    _clean(fake_get_session)
    runner = CliRunner()
    result = runner.invoke(app, ["stats"])
    assert result.exit_code == 0, result.output
    assert "[Summary]" in result.output
    assert "total_input_tokens: 0" in result.output
    assert "[Top 5 roles by cost]" in result.output
    assert "(no calls)" in result.output


def test_stats_default_with_data_shows_top_5(cli_db):
    _, fake_get_session = cli_db
    _clean(fake_get_session)
    costs = {
        "agent_conservative": Decimal("0.50"),
        "agent_qol": Decimal("0.40"),
        "agent_inv": Decimal("0.30"),
        "parser_invoice": Decimal("0.20"),
        "parser_statement": Decimal("0.10"),
        "i18n_formatter": Decimal("0.05"),
    }
    with fake_get_session() as s:
        for role, c in costs.items():
            s.add(
                LLMUsageModel(
                    timestamp=datetime.now(UTC),
                    function_role=role,
                    provider=LLMProvider.anthropic,
                    model="claude-sonnet-4-6",
                    input_tokens=10,
                    output_tokens=20,
                    latency_ms=100,
                    cost_estimate=c,
                    error=None,
                )
            )
        s.commit()
    runner = CliRunner()
    result = runner.invoke(app, ["stats"])
    assert result.exit_code == 0, result.output
    output = result.output
    # exactly 5 of 6 should be listed
    assert "agent_conservative" in output
    assert "agent_qol" in output
    assert "agent_inv" in output
    assert "parser_invoice" in output
    assert "parser_statement" in output
    assert "i18n_formatter" not in output

    # ordering: conservative > qol > inv > invoice > statement
    def pos(needle: str) -> int:
        return output.index(needle)

    assert (
        pos("agent_conservative")
        < pos("agent_qol")
        < pos("agent_inv")
        < pos("parser_invoice")
        < pos("parser_statement")
    )


def test_stats_month_invalid_format_exits_2(cli_db):
    runner = CliRunner()
    result = runner.invoke(app, ["stats", "--month", "abril"])
    assert result.exit_code == 2, result.output
    assert "must be YYYY-MM" in result.output


def test_stats_month_specific_month_isolates_window(cli_db):
    _, fake_get_session = cli_db
    _clean(fake_get_session)
    now = datetime.now(UTC)
    in_month = now.replace(day=15)
    other_month = (now.replace(day=1) - timedelta(days=1)).replace(day=15)
    with fake_get_session() as s:
        _seed(s, role="now_role", ts=in_month, cost=Decimal("0.10"))
        _seed(s, role="prev_role", ts=other_month, cost=Decimal("0.20"))
    target = f"{in_month.year:04d}-{in_month.month:02d}"
    runner = CliRunner()
    result = runner.invoke(app, ["stats", "--month", target, "--by-role"])
    assert result.exit_code == 0, result.output
    assert "now_role" in result.output
    assert "prev_role" not in result.output


def test_stats_by_role_lists_all_roles(cli_db):
    _, fake_get_session = cli_db
    _clean(fake_get_session)
    with fake_get_session() as s:
        for i in range(4):
            _seed(s, role=f"role{i}", cost=Decimal(f"0.{i + 1}0"))
    runner = CliRunner()
    result = runner.invoke(app, ["stats", "--by-role"])
    assert result.exit_code == 0, result.output
    assert "[Roles for" in result.output
    for i in range(4):
        assert f"role{i}" in result.output


def test_stats_by_role_and_by_model_mutually_exclusive(cli_db):
    runner = CliRunner()
    result = runner.invoke(app, ["stats", "--by-role", "--by-model"])
    assert result.exit_code == 2, result.output
    assert "mutually exclusive" in result.output


def test_stats_by_model_lists_all_models(cli_db):
    _, fake_get_session = cli_db
    _clean(fake_get_session)
    with fake_get_session() as s:
        _seed(s, model="m1", cost=Decimal("0.10"))
        _seed(s, model="m2", cost=Decimal("0.20"))
        _seed(s, model="m3", cost=Decimal("0.30"))
    runner = CliRunner()
    result = runner.invoke(app, ["stats", "--by-model"])
    assert result.exit_code == 0, result.output
    assert "[Models for" in result.output
    for m in ("m1", "m2", "m3"):
        assert m in result.output


def test_stats_by_role_empty_prints_no_calls(cli_db):
    _, fake_get_session = cli_db
    _clean(fake_get_session)
    runner = CliRunner()
    result = runner.invoke(app, ["stats", "--by-role"])
    assert result.exit_code == 0, result.output
    assert "(no calls)" in result.output


def test_stats_budget_subcommand_uses_snapshot(cli_db, monkeypatch):
    from datetime import date

    from polaris.infra.llm.budget import BudgetSnapshot

    fake_gate = MagicMock()
    fake_gate.snapshot.return_value = BudgetSnapshot(
        current_spend=Decimal("1.50"),
        budget=Decimal("5"),
        month=date(2026, 5, 1),
        cache_age_seconds=42,
    )
    monkeypatch.setattr("polaris.entrypoints.cli.stats.get_budget_gate", lambda: fake_gate)
    runner = CliRunner()
    result = runner.invoke(app, ["stats", "budget"])
    assert result.exit_code == 0, result.output
    assert "current_spend: 1.5" in result.output
    assert "pct_used: 30%" in result.output
    assert "cache_age_seconds: 42" in result.output


def test_stats_budget_disabled_when_zero(cli_db, monkeypatch):
    from datetime import date

    from polaris.infra.llm.budget import BudgetSnapshot

    fake_gate = MagicMock()
    fake_gate.snapshot.return_value = BudgetSnapshot(
        current_spend=Decimal("0"),
        budget=Decimal("0"),
        month=date(2026, 5, 1),
        cache_age_seconds=0,
    )
    monkeypatch.setattr("polaris.entrypoints.cli.stats.get_budget_gate", lambda: fake_gate)
    runner = CliRunner()
    result = runner.invoke(app, ["stats", "budget"])
    assert result.exit_code == 0, result.output
    assert "pct_used: disabled" in result.output


def test_stats_errors_default_limit_20(cli_db):
    _, fake_get_session = cli_db
    _clean(fake_get_session)
    now = datetime.now(UTC)
    with fake_get_session() as s:
        for i in range(25):
            _seed(s, role=f"r{i}", error=f"err{i}", ts=now - timedelta(seconds=i))
    runner = CliRunner()
    result = runner.invoke(app, ["stats", "errors"])
    assert result.exit_code == 0, result.output
    assert "[Recent LLM errors" in result.output
    error_lines = [ln for ln in result.output.splitlines() if "error=" in ln]
    assert len(error_lines) == 20


def test_stats_errors_with_limit_5(cli_db):
    _, fake_get_session = cli_db
    _clean(fake_get_session)
    now = datetime.now(UTC)
    with fake_get_session() as s:
        for i in range(10):
            _seed(s, role=f"r{i}", error=f"err{i}", ts=now - timedelta(seconds=i))
    runner = CliRunner()
    result = runner.invoke(app, ["stats", "errors", "--limit", "5"])
    assert result.exit_code == 0, result.output
    error_lines = [ln for ln in result.output.splitlines() if "error=" in ln]
    assert len(error_lines) == 5


def test_stats_errors_invalid_limit_zero_exits_nonzero(cli_db):
    runner = CliRunner()
    result = runner.invoke(app, ["stats", "errors", "--limit", "0"])
    assert result.exit_code != 0


def test_stats_errors_invalid_limit_too_high_exits_nonzero(cli_db):
    runner = CliRunner()
    result = runner.invoke(app, ["stats", "errors", "--limit", "999"])
    assert result.exit_code != 0


def test_stats_errors_with_month_filter(cli_db):
    _, fake_get_session = cli_db
    _clean(fake_get_session)
    now = datetime.now(UTC)
    in_month = now.replace(day=15)
    last_month = (now.replace(day=1) - timedelta(days=1)).replace(day=15)
    with fake_get_session() as s:
        _seed(s, error="this-month", ts=in_month)
        _seed(s, error="last-month", ts=last_month)
    target = f"{in_month.year:04d}-{in_month.month:02d}"
    runner = CliRunner()
    result = runner.invoke(app, ["stats", "errors", "--month", target])
    assert result.exit_code == 0, result.output
    assert "this-month" in result.output
    assert "last-month" not in result.output


def test_stats_errors_empty_prints_no_errors(cli_db):
    _, fake_get_session = cli_db
    _clean(fake_get_session)
    runner = CliRunner()
    result = runner.invoke(app, ["stats", "errors"])
    assert result.exit_code == 0, result.output
    assert "(no errors)" in result.output


def test_stats_subcommand_does_not_run_migrations(cli_db, monkeypatch):
    spy = MagicMock()
    monkeypatch.setattr("polaris.infra.db.startup.run_startup_migrations", spy)
    runner = CliRunner()
    runner.invoke(app, ["stats"])
    runner.invoke(app, ["stats", "budget"])
    runner.invoke(app, ["stats", "errors"])
    assert spy.call_count == 0
