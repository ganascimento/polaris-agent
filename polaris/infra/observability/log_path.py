from pathlib import Path

from polaris.infra.config import get_settings


def current_log_path() -> Path:
    return get_settings().data_dir / "logs" / "polaris.log"
