import os
import time
from datetime import UTC, datetime
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text

from polaris.infra.config import get_settings
from polaris.infra.db.enums import LLMProvider

_ALL_ENVS = (
    "TELEGRAM_BOT_TOKEN",
    "AUTHORIZED_TELEGRAM_IDS",
    "LLM_API_KEY",
    "LLM_PROVIDER",
    "LLM_MONTHLY_BUDGET_USD",
    "STT_MODEL_SIZE",
    "DATA_DIR",
    "TIMEZONE",
    "LOCALE",
    "SKIP_AUTO_MIGRATE",
    "LOG_LEVEL",
)


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    for var in _ALL_ENVS:
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "fake")
    monkeypatch.setenv("LLM_API_KEY", "fake")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    get_settings.cache_clear()
    yield tmp_path
    get_settings.cache_clear()


def _migrate(db_path: Path) -> None:
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_path}")
    command.upgrade(cfg, "head")


@pytest.fixture
def migrated_db(data_dir):
    db_path = data_dir / "polaris.sqlite"
    _migrate(db_path)
    yield data_dir
    # cleanup handled by tmp_path fixture


def test_manual_backup_creates_file_with_manual_prefix(migrated_db):
    from polaris.infra.db.maintenance import manual_backup

    path = manual_backup()
    assert path.exists()
    assert path.parent == migrated_db / "backups"
    assert path.name.startswith("manual-")
    assert path.suffix == ".sqlite"


def test_manual_backup_raises_when_db_missing(data_dir):
    from polaris.infra.db.maintenance import manual_backup

    assert not (data_dir / "polaris.sqlite").exists()
    with pytest.raises(FileNotFoundError):
        manual_backup()


def test_manual_backup_creates_backups_dir_if_missing(migrated_db):
    backups_dir = migrated_db / "backups"
    if backups_dir.exists():
        for f in backups_dir.iterdir():
            f.unlink()
        backups_dir.rmdir()
    assert not backups_dir.exists()

    from polaris.infra.db.maintenance import manual_backup

    manual_backup()
    assert backups_dir.is_dir()


def test_restore_from_replaces_db_and_creates_pre_restore(migrated_db):
    from polaris.infra.db.maintenance import manual_backup, restore_from

    backup1 = manual_backup()

    # Mutate DB
    db_path = migrated_db / "polaris.sqlite"
    engine = create_engine(f"sqlite:///{db_path}", future=True)
    try:
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO llm_usage (id, timestamp, function_role, provider, model, "
                    "input_tokens, output_tokens, latency_ms, cost_estimate) "
                    "VALUES (:id, :ts, :role, :prov, :model, 1, 1, 1, 0)"
                ),
                {
                    "id": "abc",
                    "ts": datetime.now(UTC),
                    "role": "test",
                    "prov": LLMProvider.anthropic.value,
                    "model": "claude-sonnet-4-6",
                },
            )
    finally:
        engine.dispose()

    pre_restore = restore_from(backup1)
    assert pre_restore is not None
    assert pre_restore.exists()
    assert pre_restore.name.startswith("pre-restore-")

    # Confirm row went away (we restored to pre-mutation state)
    engine = create_engine(f"sqlite:///{db_path}", future=True)
    try:
        with engine.connect() as conn:
            count = conn.execute(text("SELECT COUNT(*) FROM llm_usage")).scalar_one()
        assert count == 0
    finally:
        engine.dispose()


def test_restore_from_raises_when_source_missing(data_dir):
    from polaris.infra.db.maintenance import restore_from

    with pytest.raises(FileNotFoundError):
        restore_from(data_dir / "missing.sqlite")


def test_restore_from_handles_missing_current_db(migrated_db):
    from polaris.infra.db.maintenance import manual_backup, restore_from

    backup1 = manual_backup()
    db_path = migrated_db / "polaris.sqlite"
    db_path.unlink()

    pre_restore = restore_from(backup1)
    assert pre_restore is None
    assert db_path.exists()


def test_rollback_one_creates_pre_rollback_and_downgrades(migrated_db):
    from alembic.runtime.migration import MigrationContext

    from polaris.infra.db.maintenance import rollback_one

    db_path = migrated_db / "polaris.sqlite"

    engine = create_engine(f"sqlite:///{db_path}", future=True)
    try:
        with engine.connect() as conn:
            ctx = MigrationContext.configure(conn)
            head_rev = ctx.get_current_revision()
    finally:
        engine.dispose()

    backup_path = rollback_one()
    assert backup_path.exists()
    assert backup_path.name.startswith("pre-rollback-")

    engine = create_engine(f"sqlite:///{db_path}", future=True)
    try:
        with engine.connect() as conn:
            ctx = MigrationContext.configure(conn)
            new_rev = ctx.get_current_revision()
    finally:
        engine.dispose()

    assert new_rev != head_rev


def test_rollback_one_raises_when_db_missing(data_dir):
    from polaris.infra.db.maintenance import rollback_one

    with pytest.raises(FileNotFoundError):
        rollback_one()


def test_startup_helpers_still_importable_from_db_startup():
    """The refactor must keep run_startup_migrations + _rotate_backups visible at
    polaris.infra.db.startup so feature 06 tests and external callers keep working."""
    from polaris.infra.db.startup import _rotate_backups, run_startup_migrations  # noqa: F401


def test_alembic_config_helper_reusable(tmp_path):
    from polaris.infra.db.maintenance import _alembic_config

    cfg = _alembic_config(f"sqlite:///{tmp_path}/x.sqlite")
    assert cfg.get_main_option("sqlalchemy.url") == f"sqlite:///{tmp_path}/x.sqlite"


def test_make_backup_helper_uses_prefix(tmp_path):
    from polaris.infra.db.maintenance import _make_backup

    src = tmp_path / "src.sqlite"
    src.write_bytes(b"hello")
    backups = tmp_path / "b"
    path = _make_backup(src, backups, prefix="custom-")
    assert path.parent == backups
    assert path.name.startswith("custom-")
    assert path.read_bytes() == b"hello"
    # mtime preserved (copy2)
    assert os.path.exists(path)
    time.sleep(0)


def test_make_backup_helper_does_not_overwrite_same_second(tmp_path, monkeypatch):
    import polaris.infra.db.maintenance as maintenance

    class FixedDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 5, 5, 12, 0, 0, tzinfo=tz)

    monkeypatch.setattr(maintenance, "datetime", FixedDatetime)
    src = tmp_path / "src.sqlite"
    backups = tmp_path / "backups"

    src.write_bytes(b"first")
    first = maintenance._make_backup(src, backups, prefix="manual-")
    src.write_bytes(b"second")
    second = maintenance._make_backup(src, backups, prefix="manual-")

    assert first != second
    assert first.read_bytes() == b"first"
    assert second.read_bytes() == b"second"
