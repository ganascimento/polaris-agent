from unittest.mock import MagicMock

import pytest
from typer.testing import CliRunner

from polaris.entrypoints.cli.main import app
from polaris.infra.config import get_settings


@pytest.fixture()
def cli_env(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "x")
    monkeypatch.setenv("LLM_API_KEY", "x")
    # Root callback runs configure_logging() which would create the log file
    # via loguru's file sink — making the "missing file" branch unreachable.
    monkeypatch.setattr("polaris.infra.observability.configure_logging", lambda **kw: None)
    monkeypatch.setattr("polaris.infra.observability.logging.configure_logging", lambda **kw: None)
    get_settings.cache_clear()
    yield tmp_path
    get_settings.cache_clear()


def _make_log(tmp_path):
    log_dir = tmp_path / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    log_path = log_dir / "polaris.log"
    log_path.write_text("")
    return log_path


def _assert_path_line(output: str, expected) -> None:
    lines = [line.strip() for line in output.splitlines()]
    assert str(expected) in lines, f"expected line {expected!s} in output: {output!r}"


def test_logs_path_prints_data_dir_log_path(cli_env):
    expected = cli_env / "logs" / "polaris.log"
    runner = CliRunner()
    result = runner.invoke(app, ["logs", "path"])
    assert result.exit_code == 0, result.output
    _assert_path_line(result.output, expected)


def test_logs_path_works_when_log_missing(cli_env):
    expected = cli_env / "logs" / "polaris.log"
    assert not expected.exists()
    runner = CliRunner()
    result = runner.invoke(app, ["logs", "path"])
    assert result.exit_code == 0, result.output
    _assert_path_line(result.output, expected)


def test_logs_view_missing_file_exits_1(cli_env):
    runner = CliRunner()
    result = runner.invoke(app, ["logs", "view"])
    assert result.exit_code == 1, result.output
    assert "log file not found" in result.output


def test_logs_view_lnav_missing_exits_1(cli_env, monkeypatch):
    _make_log(cli_env)
    monkeypatch.setattr("polaris.entrypoints.cli.logs.shutil.which", lambda name: None)
    runner = CliRunner()
    result = runner.invoke(app, ["logs", "view"])
    assert result.exit_code == 1, result.output
    assert "lnav not found" in result.output


def test_logs_view_invokes_execvp_with_lnav_and_path(cli_env, monkeypatch):
    log_path = _make_log(cli_env)
    monkeypatch.setattr("polaris.entrypoints.cli.logs.shutil.which", lambda name: "/usr/bin/lnav")
    recorded: list = []
    monkeypatch.setattr(
        "polaris.entrypoints.cli.logs.os.execvp",
        lambda file, args: recorded.append((file, list(args))),
    )
    runner = CliRunner()
    result = runner.invoke(app, ["logs", "view"])
    assert result.exit_code == 0, result.output
    assert recorded == [("lnav", ["lnav", str(log_path)])]


def test_logs_tail_missing_file_exits_1(cli_env):
    runner = CliRunner()
    result = runner.invoke(app, ["logs", "tail"])
    assert result.exit_code == 1, result.output
    assert "log file not found" in result.output


def test_logs_tail_invokes_execvp_with_tail_minus_F(cli_env, monkeypatch):
    log_path = _make_log(cli_env)
    recorded: list = []
    monkeypatch.setattr(
        "polaris.entrypoints.cli.logs.os.execvp",
        lambda file, args: recorded.append((file, list(args))),
    )
    runner = CliRunner()
    result = runner.invoke(app, ["logs", "tail"])
    assert result.exit_code == 0, result.output
    assert recorded == [("tail", ["tail", "-F", str(log_path)])]


def test_logs_subcommand_does_not_run_migrations(cli_env, monkeypatch):
    spy = MagicMock()
    monkeypatch.setattr("polaris.infra.db.startup.run_startup_migrations", spy)
    monkeypatch.setattr(
        "polaris.entrypoints.cli.logs.os.execvp",
        lambda file, args: None,
    )
    monkeypatch.setattr("polaris.entrypoints.cli.logs.shutil.which", lambda name: "/usr/bin/lnav")
    _make_log(cli_env)
    runner = CliRunner()
    runner.invoke(app, ["logs", "path"])
    runner.invoke(app, ["logs", "view"])
    runner.invoke(app, ["logs", "tail"])
    assert spy.call_count == 0
