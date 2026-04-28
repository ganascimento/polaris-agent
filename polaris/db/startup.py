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


def _make_pre_migrate_backup(db_path: Path, backups_dir: Path) -> Path:
    backups_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    dest = backups_dir / f"pre-migrate-{ts}.sqlite"
    shutil.copy2(db_path, dest)
    logger.info("pre-migrate backup created: {}", dest)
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


def run_startup_migrations() -> None:
    settings = get_settings()
    if settings.skip_auto_migrate:
        logger.info("auto-migrate skipped via SKIP_AUTO_MIGRATE")
        return

    db_path = settings.data_dir / "polaris.sqlite"
    backups_dir = settings.data_dir / "backups"
    backup_path: Path | None = None

    if db_path.exists():
        backup_path = _make_pre_migrate_backup(db_path, backups_dir)
    else:
        backups_dir.mkdir(parents=True, exist_ok=True)

    cfg = _alembic_config(settings.database_url)

    logger.info("running alembic upgrade head")
    try:
        command.upgrade(cfg, "head")
    except Exception as exc:
        logger.error(
            "alembic upgrade failed: {}; restore via 'polaris db restore {}' "
            "and downgrade the image",
            exc,
            backup_path,
        )
        raise
    logger.info("alembic upgrade head completed")

    _rotate_backups(backups_dir, prefix="pre-migrate-", keep=10)
