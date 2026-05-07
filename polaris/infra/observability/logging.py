import sys

from loguru import logger

from polaris.infra.config import get_settings
from polaris.infra.observability.log_path import current_log_path
from polaris.infra.observability.redaction import redact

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


def configure_logging(stdout_level: str | None = None) -> None:
    """Wire stdout + rotating file sinks. `stdout_level` overrides the threshold
    of the stdout sink only — admin CLI subcommands pass `WARNING` to keep INFO
    boot lines off the user's terminal while preserving them in the log file.
    """
    settings = get_settings()
    log_path = current_log_path()
    log_path.parent.mkdir(parents=True, exist_ok=True)

    logger.remove()
    logger.add(
        sys.stdout,
        level=stdout_level or settings.log_level,
        format=_LOG_FORMAT,
        filter=_redaction_filter,
    )
    logger.add(
        log_path,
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
        log_path,
    )
