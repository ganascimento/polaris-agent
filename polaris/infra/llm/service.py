from datetime import UTC, datetime

from sqlalchemy.orm import Session

from polaris.infra.config import get_settings
from polaris.infra.db.enums import LLMProvider
from polaris.infra.llm.defaults import default_model_for
from polaris.infra.llm.domain.llm_config import LLMConfig
from polaris.infra.llm.repository import LLMConfigRepository


class LLMConfigService:
    def __init__(self, session: Session) -> None:
        self._repo = LLMConfigRepository(session)

    def load_or_default(self) -> LLMConfig:
        existing = self._repo.load()
        if existing is not None:
            return existing
        settings = get_settings()
        provider = LLMProvider(settings.llm_provider)
        bootstrap = LLMConfig(
            id=1,
            provider=provider,
            model=default_model_for(provider),
            api_key=settings.llm_api_key,
            updated_at=datetime.now(UTC),
        )
        return self._repo.save(bootstrap)

    def save(self, provider: LLMProvider, model: str, api_key: str) -> LLMConfig:
        return self._repo.save(
            LLMConfig(
                id=1,
                provider=provider,
                model=model,
                api_key=api_key,
                updated_at=datetime.now(UTC),
            )
        )
