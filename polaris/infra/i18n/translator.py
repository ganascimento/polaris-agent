"""i18n translator: single entry point for user-facing translated strings.

`t(key, locale=None, **params)` resolves a dot-pathed key from a per-locale
JSON catalogue, applies named placeholder substitution via `str.format_map`,
and falls back gracefully (logs a warning, returns the key) when the key or
a placeholder is missing — never raises in the bot's hot path.

Catalogues live in `polaris/infra/i18n/locales/{pt-BR,en-US}.json` and are loaded
lazily via `importlib.resources`, then cached in `_CATALOG_CACHE` for the
process lifetime (catalogues only change on re-deploy).
"""

from __future__ import annotations

import importlib.resources
import json
from typing import Any

from loguru import logger

_CATALOG_CACHE: dict[str, dict[str, str]] = {}
_DEFAULT_LOCALE = "pt-BR"
SUPPORTED_LOCALES = frozenset({"pt-BR", "en-US"})

# Process-lifetime cache of the resolved runtime locale. Populated lazily on
# the first `t()` call without an explicit locale; invalidated by
# `LocaleConfigService.set()` so a CLI `polaris locale set` updates the value
# for any in-process bot loop. Per-call DB hits would deadlock SQLite when
# `t()` runs inside a parent transaction (e.g. the bot handler's UoW).
_CURRENT_LOCALE_CACHE: str | None = None


def invalidate_current_locale() -> None:
    global _CURRENT_LOCALE_CACHE
    _CURRENT_LOCALE_CACHE = None


def _load_catalog(locale: str) -> dict[str, str]:
    if locale in _CATALOG_CACHE:
        return _CATALOG_CACHE[locale]
    resource = importlib.resources.files("polaris.infra.i18n.locales").joinpath(f"{locale}.json")
    data = json.loads(resource.read_text(encoding="utf-8"))
    _CATALOG_CACHE[locale] = data
    return data


def t(key: str, locale: str | None = None, **params: Any) -> str:
    global _CURRENT_LOCALE_CACHE
    effective_locale = locale
    if effective_locale is None:
        if _CURRENT_LOCALE_CACHE is None:
            # Lazy import: service.py imports translator constants, so
            # resolving the current locale at module-load time would create
            # a cycle.
            from polaris.infra.i18n.service import LocaleConfigService

            _CURRENT_LOCALE_CACHE = LocaleConfigService.current_static()
        effective_locale = _CURRENT_LOCALE_CACHE
    if effective_locale not in SUPPORTED_LOCALES:
        logger.warning(
            "i18n unsupported locale={}, falling back to {}",
            effective_locale,
            _DEFAULT_LOCALE,
        )
        effective_locale = _DEFAULT_LOCALE
    catalog = _load_catalog(effective_locale)
    template = catalog.get(key)
    if template is None:
        logger.warning("i18n key not found: {} (locale={})", key, effective_locale)
        return key
    try:
        return template.format_map(params)
    except (KeyError, IndexError) as exc:
        logger.warning("i18n missing param for key={}: {}", key, exc)
        return template
