from pathlib import Path

from alembic import command
from loguru import logger

from polaris.infra.config import get_settings
from polaris.infra.db.maintenance import _alembic_config, _make_backup, _rotate_backups

__all__ = ["_rotate_backups", "command", "run_startup_migrations"]


def run_startup_migrations() -> None:
    settings = get_settings()
    if settings.skip_auto_migrate:
        logger.info("auto-migrate skipped via SKIP_AUTO_MIGRATE")
        return

    db_path = settings.data_dir / "polaris.sqlite"
    backups_dir = settings.data_dir / "backups"
    backup_path: Path | None = None

    if db_path.exists():
        backup_path = _make_backup(db_path, backups_dir, prefix="pre-migrate-")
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
