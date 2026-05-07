from polaris.infra.db.mapper import Mapper
from polaris.infra.db.models.locale_config import LocaleConfigModel
from polaris.infra.i18n.domain.locale_config import LocaleConfig


class LocaleConfigMapper(Mapper[LocaleConfigModel, LocaleConfig]):
    model = LocaleConfigModel
    entity = LocaleConfig
    # `id` is a singleton-bound surrogate (always 1, enforced by the table's
    # CheckConstraint), not a domain attribute — the entity carries only the
    # locale value and its update timestamp.
    ignore_columns = frozenset({"id"})
