import sys

from loguru import logger

from polaris.config import get_settings
from polaris.observability.redaction import redact

_LOG_FORMAT = (
    "{time:YYYY-MM-DD HH:mm:ss.SSS!UTC} | {level: <8} | {name}:{function}:{line} | {message}"
)


def _redaction_filter(record: dict) -> bool:
    record["message"] = redact(record["message"]) or ""
    extras = record.get("extra")
    if extras:
        record["extra"] = {
            key: (redact(value) if isinstance(value, str) else value)
            for key, value in extras.items()
        }
    return True


def configure_logging() -> None:
    settings = get_settings()
    logs_dir = settings.data_dir / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)

    logger.remove()
    logger.add(
        sys.stdout,
        level=settings.log_level,
        format=_LOG_FORMAT,
        filter=_redaction_filter,
    )
    logger.add(
        logs_dir / "polaris.log",
        level=settings.log_level,
        format=_LOG_FORMAT,
        filter=_redaction_filter,
        rotation="00:00",
        retention="7 days",
        compression="gz",
        enqueue=True,
    )
    logger.info(
        "logging configured: level={}, file={}, rotation=daily, retention=7d",
        settings.log_level,
        logs_dir / "polaris.log",
    )
