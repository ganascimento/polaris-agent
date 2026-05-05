import shutil
from datetime import datetime, timezone
from pathlib import Path

from alembic import command
from alembic.config import Config
from loguru import logger

from polaris.config import get_settings


def _alembic_config(database_url: str) -> Config:
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", database_url)
    return cfg


def _make_backup(db_path: Path, backups_dir: Path, prefix: str) -> Path:
    backups_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    dest = backups_dir / f"{prefix}{ts}.sqlite"
    counter = 1
    while dest.exists():
        dest = backups_dir / f"{prefix}{ts}-{counter}.sqlite"
        counter += 1
    shutil.copy2(db_path, dest)
    logger.info("{} backup created: {}", prefix.rstrip("-"), dest)
    return dest


def _rotate_backups(backups_dir: Path, prefix: str, keep: int) -> list[Path]:
    if not backups_dir.exists():
        return []
    candidates = sorted(
        backups_dir.glob(f"{prefix}*.sqlite"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    if len(candidates) <= keep:
        return []
    to_delete = candidates[keep:]
    for path in to_delete:
        path.unlink()
    logger.info("rotated backups: kept {}, deleted {}", keep, len(to_delete))
    return to_delete


def manual_backup() -> Path:
    settings = get_settings()
    db_path = settings.data_dir / "polaris.sqlite"
    if not db_path.exists():
        raise FileNotFoundError(f"database not found at {db_path}")
    backups_dir = settings.data_dir / "backups"
    return _make_backup(db_path, backups_dir, prefix="manual-")


def restore_from(source: Path) -> Path | None:
    if not source.exists() or not source.is_file():
        raise FileNotFoundError(f"backup file not found: {source}")
    settings = get_settings()
    db_path = settings.data_dir / "polaris.sqlite"
    backups_dir = settings.data_dir / "backups"
    pre_restore: Path | None = None
    if db_path.exists():
        pre_restore = _make_backup(db_path, backups_dir, prefix="pre-restore-")
    else:
        logger.warning("no current database to back up before restore at {}", db_path)
    shutil.copy2(source, db_path)
    logger.info("database restored from {} (pre-restore backup: {})", source, pre_restore)
    return pre_restore


def rollback_one() -> Path:
    settings = get_settings()
    db_path = settings.data_dir / "polaris.sqlite"
    if not db_path.exists():
        raise FileNotFoundError(f"database not found at {db_path}")
    backups_dir = settings.data_dir / "backups"
    backup_path = _make_backup(db_path, backups_dir, prefix="pre-rollback-")
    cfg = _alembic_config(settings.database_url)
    logger.info("running alembic downgrade -1")
    try:
        command.downgrade(cfg, "-1")
    except Exception as exc:
        logger.error(
            "alembic downgrade failed: {}; restore via 'polaris db restore {}'",
            exc,
            backup_path,
        )
        raise
    logger.info("alembic downgrade -1 completed")
    return backup_path
