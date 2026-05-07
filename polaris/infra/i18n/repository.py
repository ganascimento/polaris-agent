from sqlalchemy import select
from sqlalchemy.orm import Session

from polaris.infra.db.models.locale_config import LocaleConfigModel
from polaris.infra.db.upsert import upsert_returning_model
from polaris.infra.i18n.domain.locale_config import LocaleConfig
from polaris.infra.i18n.mapper import LocaleConfigMapper


class LocaleConfigRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def load(self) -> LocaleConfig | None:
        row = self._session.execute(
            select(LocaleConfigModel).where(LocaleConfigModel.id == 1)
        ).scalar_one_or_none()
        if row is None:
            return None
        return LocaleConfigMapper.to_entity(row)

    def save(self, config: LocaleConfig) -> LocaleConfig:
        row = upsert_returning_model(
            self._session,
            LocaleConfigModel,
            conflict_columns=["id"],
            values={
                "id": 1,
                "locale": config.locale,
                "updated_at": config.updated_at,
            },
        )
        return LocaleConfigMapper.to_entity(row)
