from __future__ import annotations

from decimal import Decimal

import pytest
from sqlalchemy import text
from typer.testing import CliRunner

from polaris.entrypoints.cli.market import market_app


@pytest.fixture(autouse=True)
def _patch_market_session(cli_db, monkeypatch):
    _, fake_get_session = cli_db
    monkeypatch.setattr(
        "polaris.entrypoints.cli.market.get_session", fake_get_session, raising=False
    )
    yield


def test_show_with_data(cli_db):
    runner = CliRunner()
    result = runner.invoke(market_app, ["show"])
    assert result.exit_code == 0, result.output
    assert "cdi_yearly" in result.output
    assert "selic_yearly" in result.output
    assert "inflation_yearly" in result.output
    assert "user_benchmark_pct_of_cdi" in result.output


def test_show_empty_db(cli_db):
    engine, fake_get_session = cli_db
    with fake_get_session() as session:
        session.execute(text("DELETE FROM market_rate"))
        session.commit()
    runner = CliRunner()
    result = runner.invoke(market_app, ["show"])
    assert result.exit_code == 0, result.output
    assert "no market rates configured" in result.output


def test_set_known_key(cli_db):
    runner = CliRunner()
    result = runner.invoke(market_app, ["set", "cdi_yearly", "13"])
    assert result.exit_code == 0, result.output
    assert "updated cdi_yearly = 13" in result.output

    engine, fake_get_session = cli_db
    with fake_get_session() as session:
        value = session.execute(
            text("SELECT value FROM market_rate WHERE key = 'cdi_yearly'")
        ).scalar_one()
    assert Decimal(str(value)) == Decimal("13")


def test_set_unknown_key(cli_db):
    runner = CliRunner()
    result = runner.invoke(market_app, ["set", "unknown_key", "1"])
    assert result.exit_code != 0
    combined = result.output + (result.stderr if hasattr(result, "stderr") else "")
    assert "Unknown key" in combined or "unknown_key" in combined
    assert "cdi_yearly" in combined


def test_set_non_numeric_value(cli_db):
    runner = CliRunner()
    result = runner.invoke(market_app, ["set", "cdi_yearly", "abc"])
    assert result.exit_code != 0
    combined = result.output + (result.stderr if hasattr(result, "stderr") else "")
    assert "Value must be a number" in combined


def test_set_negative_value(cli_db):
    runner = CliRunner()
    result = runner.invoke(market_app, ["set", "cdi_yearly", "--", "-5"])
    assert result.exit_code != 0
    combined = result.output + (result.stderr if hasattr(result, "stderr") else "")
    assert "Value must be positive" in combined


def test_market_no_args_shows_help(cli_db):
    runner = CliRunner()
    result = runner.invoke(market_app, [])
    combined = result.output + (result.stderr if hasattr(result, "stderr") else "")
    assert "Usage:" in combined or "Show" in combined or "Set" in combined
