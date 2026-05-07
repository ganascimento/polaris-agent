from pathlib import Path
from unittest.mock import MagicMock

import pytest
from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from sqlalchemy import create_engine
from typer.testing import CliRunner

from polaris.entrypoints.cli.main import app
from polaris.infra.config import get_settings


@pytest.fixture
def cli_db_env(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "x")
    monkeypatch.setenv("LLM_API_KEY", "x")
    # Avoid loguru creating files via configure_logging
    monkeypatch.setattr("polaris.infra.observability.configure_logging", lambda **kw: None)
    monkeypatch.setattr("polaris.infra.observability.logging.configure_logging", lambda **kw: None)
    get_settings.cache_clear()

    db_path = tmp_path / "polaris.sqlite"
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_path}")
    command.upgrade(cfg, "head")

    yield tmp_path
    get_settings.cache_clear()


def _current_revision(db_path: Path) -> str | None:
    engine = create_engine(f"sqlite:///{db_path}", future=True)
    try:
        with engine.connect() as conn:
            ctx = MigrationContext.configure(conn)
            return ctx.get_current_revision()
    finally:
        engine.dispose()


def test_db_migrate_idempotent_when_at_head(cli_db_env):
    runner = CliRunner()
    result = runner.invoke(app, ["db", "migrate"])
    assert result.exit_code == 0, result.output
    assert "database migrated to head" in result.output
    assert any((cli_db_env / "backups").glob("pre-migrate-*.sqlite"))


def test_db_migrate_propagates_failure(cli_db_env, monkeypatch):
    def boom():
        raise RuntimeError("oops")

    monkeypatch.setattr("polaris.entrypoints.cli.db.run_startup_migrations", boom)
    runner = CliRunner()
    result = runner.invoke(app, ["db", "migrate"])
    assert result.exit_code == 1, result.output
    assert "migration failed: oops" in result.output


def test_db_backup_writes_manual_file(cli_db_env):
    runner = CliRunner()
    result = runner.invoke(app, ["db", "backup"])
    assert result.exit_code == 0, result.output
    assert "backup created:" in result.output
    backups = list((cli_db_env / "backups").glob("manual-*.sqlite"))
    assert len(backups) == 1


def test_db_backup_db_missing(cli_db_env):
    (cli_db_env / "polaris.sqlite").unlink()
    runner = CliRunner()
    result = runner.invoke(app, ["db", "backup"])
    assert result.exit_code == 1, result.output
    assert "database not found" in result.output


def test_db_rollback_aborts_without_confirmation(cli_db_env):
    head = _current_revision(cli_db_env / "polaris.sqlite")
    runner = CliRunner()
    result = runner.invoke(app, ["db", "rollback"], input="\n")
    assert result.exit_code == 0, result.output
    assert "aborted" in result.output
    assert _current_revision(cli_db_env / "polaris.sqlite") == head


def test_db_rollback_with_yes_skips_confirmation(cli_db_env):
    head = _current_revision(cli_db_env / "polaris.sqlite")
    runner = CliRunner()
    result = runner.invoke(app, ["db", "rollback", "--yes"])
    assert result.exit_code == 0, result.output
    assert "rolled back" in result.output
    assert any((cli_db_env / "backups").glob("pre-rollback-*.sqlite"))
    assert _current_revision(cli_db_env / "polaris.sqlite") != head


def test_db_rollback_y_short_alias(cli_db_env):
    head = _current_revision(cli_db_env / "polaris.sqlite")
    runner = CliRunner()
    result = runner.invoke(app, ["db", "rollback", "-y"])
    assert result.exit_code == 0, result.output
    assert "rolled back" in result.output
    assert _current_revision(cli_db_env / "polaris.sqlite") != head


def test_db_rollback_propagates_failure(cli_db_env, monkeypatch):
    def boom():
        raise RuntimeError("crash")

    monkeypatch.setattr("polaris.entrypoints.cli.db.rollback_one", boom)
    runner = CliRunner()
    result = runner.invoke(app, ["db", "rollback", "--yes"])
    assert result.exit_code == 1, result.output
    assert "rollback failed:" in result.output
    assert "polaris db restore" in result.output


def test_db_restore_aborts_without_confirmation(cli_db_env):
    from polaris.infra.db.maintenance import manual_backup

    backup1 = manual_backup()
    runner = CliRunner()
    result = runner.invoke(app, ["db", "restore", str(backup1)], input="\n")
    assert result.exit_code == 0, result.output
    assert "aborted" in result.output


def test_db_restore_with_yes_replaces_db(cli_db_env):
    from polaris.infra.db.maintenance import manual_backup

    backup1 = manual_backup()
    runner = CliRunner()
    result = runner.invoke(app, ["db", "restore", str(backup1), "--yes"])
    assert result.exit_code == 0, result.output
    assert "database restored" in result.output
    assert any((cli_db_env / "backups").glob("pre-restore-*.sqlite"))


def test_db_restore_missing_file_exits_1(cli_db_env):
    runner = CliRunner()
    result = runner.invoke(app, ["db", "restore", "/tmp/does-not-exist-anywhere.sqlite", "--yes"])
    assert result.exit_code == 1, result.output
    assert "backup file not found" in result.output


def test_db_subcommand_does_not_run_migrations_via_callback(cli_db_env, monkeypatch):
    spy = MagicMock()
    monkeypatch.setattr("polaris.infra.db.startup.run_startup_migrations", spy)
    runner = CliRunner()
    runner.invoke(app, ["db", "backup"])
    runner.invoke(app, ["db", "rollback"], input="n\n")
    assert spy.call_count == 0
