from sqlalchemy import select
from sqlalchemy.orm import Session

from polaris.infra.db.models.llm_config import LLMConfigModel
from polaris.infra.db.upsert import upsert_returning_model
from polaris.infra.llm.domain.llm_config import LLMConfig
from polaris.infra.llm.domain.llm_usage import LLMUsageRecord
from polaris.infra.llm.mapper import LLMConfigMapper, LLMUsageMapper


class LLMConfigRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def load(self) -> LLMConfig | None:
        row = self._session.execute(
            select(LLMConfigModel).where(LLMConfigModel.id == 1)
        ).scalar_one_or_none()
        if row is None:
            return None
        return LLMConfigMapper.to_entity(row)

    def save(self, config: LLMConfig) -> LLMConfig:
        row = upsert_returning_model(
            self._session,
            LLMConfigModel,
            conflict_columns=["id"],
            values={
                "id": 1,
                "provider": config.provider,
                "model": config.model,
                "api_key": config.api_key,
                "updated_at": config.updated_at,
            },
        )
        return LLMConfigMapper.to_entity(row)


class LLMUsageRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def record(self, record: LLMUsageRecord) -> None:
        row = LLMUsageMapper.to_model(record)
        self._session.add(row)
        self._session.flush()
