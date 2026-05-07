from polaris.infra.i18n.domain.locale_config import LocaleConfig
from polaris.infra.i18n.repository import LocaleConfigRepository
from polaris.infra.i18n.service import LocaleConfigService
from polaris.infra.i18n.translator import SUPPORTED_LOCALES, t

__all__ = [
    "SUPPORTED_LOCALES",
    "LocaleConfig",
    "LocaleConfigRepository",
    "LocaleConfigService",
    "t",
]
