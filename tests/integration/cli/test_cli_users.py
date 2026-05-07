from unittest.mock import MagicMock

from typer.testing import CliRunner

from polaris.entrypoints.cli.main import app
from polaris.users import AuthorizedUserService


def test_users_list_empty(cli_db):
    runner = CliRunner()
    result = runner.invoke(app, ["users", "list"])
    assert result.exit_code == 0, result.output
    assert "no authorized users" in result.output


def test_users_add_persists(cli_db):
    runner = CliRunner()
    result = runner.invoke(app, ["users", "add", "12345", "--label", "phone"])
    assert result.exit_code == 0, result.output
    assert "authorized telegram_user_id=12345" in result.output
    assert "phone" in result.output

    engine, fake_get_session = cli_db
    with fake_get_session() as session:
        rows = AuthorizedUserService(session).list_all()
    assert len(rows) == 1
    assert rows[0].telegram_user_id == 12345
    assert rows[0].label == "phone"


def test_users_add_then_list_shows_user(cli_db):
    runner = CliRunner()
    runner.invoke(app, ["users", "add", "555", "--label", "tablet"])
    result = runner.invoke(app, ["users", "list"])
    assert result.exit_code == 0
    assert "555" in result.output
    assert "tablet" in result.output


def test_users_remove_existing(cli_db):
    runner = CliRunner()
    runner.invoke(app, ["users", "add", "12345"])
    result = runner.invoke(app, ["users", "remove", "12345"])
    assert result.exit_code == 0
    assert "removed" in result.output

    engine, fake_get_session = cli_db
    with fake_get_session() as session:
        rows = AuthorizedUserService(session).list_all()
    assert rows == []


def test_users_remove_nonexistent_idempotent(cli_db):
    runner = CliRunner()
    result = runner.invoke(app, ["users", "remove", "999"])
    assert result.exit_code == 0
    assert "was not authorized" in result.output


def test_users_add_invalid_id_arg(cli_db):
    runner = CliRunner()
    result = runner.invoke(app, ["users", "add", "abc"])
    assert result.exit_code != 0


def test_users_subcommand_does_not_run_migrations(cli_db, monkeypatch):
    spy = MagicMock()
    monkeypatch.setattr("polaris.infra.db.startup.run_startup_migrations", spy)
    runner = CliRunner()
    runner.invoke(app, ["users", "list"])
    assert spy.call_count == 0
