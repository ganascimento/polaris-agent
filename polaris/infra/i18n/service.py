from datetime import UTC, datetime

from loguru import logger
from sqlalchemy.orm import Session

from polaris.infra.config import get_settings
from polaris.infra.db import engine as _engine_module
from polaris.infra.i18n.domain.locale_config import LocaleConfig
from polaris.infra.i18n.repository import LocaleConfigRepository
from polaris.infra.i18n.translator import (
    _DEFAULT_LOCALE,
    SUPPORTED_LOCALES,
    invalidate_current_locale,
)


class LocaleConfigService:
    def __init__(self, session: Session) -> None:
        self._session = session
        self._repo = LocaleConfigRepository(session)

    def load_or_default(self) -> LocaleConfig:
        existing = self._repo.load()
        if existing is not None:
            return existing
        settings_locale = get_settings().locale or _DEFAULT_LOCALE
        config = LocaleConfig(locale=settings_locale, updated_at=datetime.now(UTC))
        return self._repo.save(config)

    def current(self) -> str:
        return self.load_or_default().locale

    def set(self, locale: str) -> None:
        if locale not in SUPPORTED_LOCALES:
            raise ValueError(f"unsupported locale: {locale!r} (valid: {sorted(SUPPORTED_LOCALES)})")
        config = LocaleConfig(locale=locale, updated_at=datetime.now(UTC))
        self._repo.save(config)
        invalidate_current_locale()

    @classmethod
    def current_static(cls) -> str:
        # owns_session pattern (notes.md feature 10): callers (notably `t()`)
        # don't have a session; we open one, commit the bootstrap row if any,
        # and hand back just the locale string. When the DB is unavailable
        # (e.g. SQLite locked by a parent transaction), fall back to env/
        # default so the bot's hot path never raises on translation lookups.
        try:
            with _engine_module.get_session() as session:
                try:
                    value = cls(session).current()
                    session.commit()
                    return value
                except Exception:
                    session.rollback()
                    raise
        except Exception as exc:
            logger.debug("i18n: DB unavailable, using env/default locale: {}", exc)
            return get_settings().locale or _DEFAULT_LOCALE
