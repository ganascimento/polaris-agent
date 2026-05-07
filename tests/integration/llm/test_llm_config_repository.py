import time
from datetime import UTC, datetime
from unittest.mock import MagicMock

from sqlalchemy import func, select

from polaris.infra.db.enums import LLMProvider
from polaris.infra.db.models.llm_config import LLMConfigModel
from polaris.infra.llm import LLMConfigRepository
from polaris.infra.llm.domain.llm_config import LLMConfig


def _now() -> datetime:
    return datetime.now(UTC)


def _cfg(api_key: str = "k", provider: LLMProvider = LLMProvider.anthropic) -> LLMConfig:
    return LLMConfig(
        id=1,
        provider=provider,
        model="claude-sonnet-4-6",
        api_key=api_key,
        updated_at=_now(),
    )


def test_load_returns_none_when_empty(integration_db_session):
    repo = LLMConfigRepository(integration_db_session)
    assert repo.load() is None


def test_save_creates_singleton(integration_db_session):
    repo = LLMConfigRepository(integration_db_session)
    repo.save(_cfg())
    integration_db_session.flush()

    loaded = repo.load()
    assert loaded is not None
    assert loaded.provider == LLMProvider.anthropic
    assert loaded.model == "claude-sonnet-4-6"
    assert loaded.api_key == "k"
    assert loaded.updated_at is not None


def test_save_twice_updates_in_place(integration_db_session):
    repo = LLMConfigRepository(integration_db_session)
    repo.save(_cfg(api_key="A"))
    integration_db_session.flush()
    repo.save(_cfg(api_key="B"))
    integration_db_session.flush()

    count = integration_db_session.scalar(select(func.count()).select_from(LLMConfigModel))
    assert count == 1
    assert repo.load().api_key == "B"


def test_save_twice_updates_timestamp(integration_db_session):
    repo = LLMConfigRepository(integration_db_session)
    repo.save(_cfg(api_key="A"))
    integration_db_session.flush()
    first = repo.load().updated_at

    time.sleep(1.1)
    repo.save(_cfg(api_key="B"))
    integration_db_session.flush()
    second = repo.load().updated_at

    assert second > first


def test_save_uses_upsert_helper(integration_db_session, monkeypatch):
    from polaris.infra.llm import repository as repo_mod

    spy = MagicMock(wraps=repo_mod.upsert_returning_model)
    monkeypatch.setattr("polaris.infra.llm.repository.upsert_returning_model", spy)

    LLMConfigRepository(integration_db_session).save(_cfg())

    spy.assert_called_once()
    kwargs = spy.call_args.kwargs
    assert kwargs["conflict_columns"] == ["id"]


def test_repository_returns_entity_not_model(integration_db_session):
    repo = LLMConfigRepository(integration_db_session)
    repo.save(_cfg())
    integration_db_session.flush()
    result = repo.load()
    assert isinstance(result, LLMConfig)
    assert not isinstance(result, LLMConfigModel)


def test_repository_does_not_commit(integration_db_session, monkeypatch):
    spy = MagicMock()
    monkeypatch.setattr(integration_db_session, "commit", spy)

    repo = LLMConfigRepository(integration_db_session)
    repo.save(_cfg())

    assert spy.call_count == 0
