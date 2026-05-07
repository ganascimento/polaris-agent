"""Domain entity for the `locale_config` singleton.

Pure dataclass — no ORM, no I/O. Invariant: `locale` must be one of the
`SUPPORTED_LOCALES` declared in the translator module.
"""

from dataclasses import dataclass
from datetime import datetime

from polaris.infra.i18n.translator import SUPPORTED_LOCALES


@dataclass
class LocaleConfig:
    locale: str
    updated_at: datetime | None = None

    def __post_init__(self) -> None:
        if self.locale not in SUPPORTED_LOCALES:
            raise ValueError(
                f"unsupported locale: {self.locale!r} (valid: {sorted(SUPPORTED_LOCALES)})"
            )
