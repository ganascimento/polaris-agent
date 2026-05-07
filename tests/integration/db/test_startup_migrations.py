import os
import time
from pathlib import Path
from unittest.mock import patch

import pytest
from loguru import logger
from sqlalchemy import create_engine, inspect

from polaris.infra.config import get_settings
from polaris.infra.db.startup import _rotate_backups, run_startup_migrations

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
def isolated_data_dir(tmp_path, monkeypatch):
    for var in _ALL_ENVS:
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "fake")
    monkeypatch.setenv("LLM_API_KEY", "fake")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    get_settings.cache_clear()
    yield tmp_path
    get_settings.cache_clear()


def _capture_logs():
    buffer: list[str] = []
    handler_id = logger.add(lambda msg: buffer.append(str(msg)), level="DEBUG")
    return buffer, handler_id


def test_skip_when_env_set(isolated_data_dir, monkeypatch):
    monkeypatch.setenv("SKIP_AUTO_MIGRATE", "true")
    get_settings.cache_clear()
    run_startup_migrations()
    assert not (isolated_data_dir / "polaris.sqlite").exists()
    assert not (isolated_data_dir / "backups").exists()


def test_first_boot_no_db_runs_upgrade(isolated_data_dir):
    run_startup_migrations()
    db_path = isolated_data_dir / "polaris.sqlite"
    assert db_path.exists()

    engine = create_engine(f"sqlite:///{db_path}", future=True)
    try:
        tables = set(inspect(engine).get_table_names()) - {"alembic_version"}
        assert len(tables) == 20
    finally:
        engine.dispose()

    backups_dir = isolated_data_dir / "backups"
    assert backups_dir.is_dir()
    assert list(backups_dir.glob("pre-migrate-*.sqlite")) == []


def test_existing_db_creates_backup_then_upgrades(isolated_data_dir):
    db_path = isolated_data_dir / "polaris.sqlite"
    db_path.write_bytes(b"")

    run_startup_migrations()

    backups = list((isolated_data_dir / "backups").glob("pre-migrate-*.sqlite"))
    assert len(backups) == 1

    engine = create_engine(f"sqlite:///{db_path}", future=True)
    try:
        tables = set(inspect(engine).get_table_names()) - {"alembic_version"}
        assert len(tables) == 20
    finally:
        engine.dispose()


def test_backup_rotation_keeps_10(isolated_data_dir):
    db_path = isolated_data_dir / "polaris.sqlite"
    db_path.write_bytes(b"")
    backups_dir = isolated_data_dir / "backups"
    backups_dir.mkdir()

    now = time.time()
    for idx in range(12):
        path = backups_dir / f"pre-migrate-2026010{idx % 9}-12000{idx}.sqlite"
        path.write_bytes(b"")
        os.utime(path, (now - (12 - idx) * 86400, now - (12 - idx) * 86400))

    run_startup_migrations()

    survivors = list(backups_dir.glob("pre-migrate-*.sqlite"))
    assert len(survivors) == 10


def test_manual_backups_not_rotated(isolated_data_dir):
    db_path = isolated_data_dir / "polaris.sqlite"
    db_path.write_bytes(b"")
    backups_dir = isolated_data_dir / "backups"
    backups_dir.mkdir()

    now = time.time()
    for idx in range(12):
        path = backups_dir / f"pre-migrate-2026010{idx % 9}-12000{idx}.sqlite"
        path.write_bytes(b"")
        os.utime(path, (now - (12 - idx) * 86400, now - (12 - idx) * 86400))

    for idx in range(5):
        manual = backups_dir / f"manual-2026010{idx}.sqlite"
        manual.write_bytes(b"")

    run_startup_migrations()

    manual_survivors = list(backups_dir.glob("manual-*.sqlite"))
    pre_survivors = list(backups_dir.glob("pre-migrate-*.sqlite"))
    assert len(manual_survivors) == 5
    assert len(pre_survivors) == 10


def test_upgrade_failure_propagates(isolated_data_dir):
    db_path = isolated_data_dir / "polaris.sqlite"
    db_path.write_bytes(b"")

    buffer, handler_id = _capture_logs()
    try:
        with patch(
            "polaris.infra.db.startup.command.upgrade", side_effect=RuntimeError("simulated")
        ):
            with pytest.raises(RuntimeError):
                run_startup_migrations()
    finally:
        logger.remove(handler_id)

    backups = list((isolated_data_dir / "backups").glob("pre-migrate-*.sqlite"))
    assert len(backups) == 1

    joined = "".join(buffer)
    assert "alembic upgrade failed" in joined
    assert "polaris db restore" in joined


def test_rotate_helper_handles_fewer_than_keep(tmp_path: Path):
    for idx in range(3):
        (tmp_path / f"pre-migrate-202601{idx:02d}.sqlite").write_bytes(b"")
    deleted = _rotate_backups(tmp_path, prefix="pre-migrate-", keep=10)
    assert deleted == []
    assert len(list(tmp_path.glob("pre-migrate-*.sqlite"))) == 3


def test_rotate_helper_ignores_other_prefixes(tmp_path: Path):
    now = time.time()
    for idx in range(5):
        path = tmp_path / f"pre-migrate-202601{idx:02d}.sqlite"
        path.write_bytes(b"")
        os.utime(path, (now - (5 - idx) * 3600, now - (5 - idx) * 3600))
    for idx in range(5):
        (tmp_path / f"manual-202601{idx:02d}.sqlite").write_bytes(b"")

    _rotate_backups(tmp_path, prefix="pre-migrate-", keep=2)

    pre = list(tmp_path.glob("pre-migrate-*.sqlite"))
    manual = list(tmp_path.glob("manual-*.sqlite"))
    assert len(pre) == 2
    assert len(manual) == 5
