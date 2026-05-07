from datetime import UTC
from unittest.mock import MagicMock

import pytest
import respx
from langchain_anthropic import ChatAnthropic
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_openai import ChatOpenAI
from sqlalchemy import select
from sqlalchemy.orm import Session

from polaris.infra.config import get_settings
from polaris.infra.db.enums import LLMProvider
from polaris.infra.db.models.llm_config import LLMConfigModel
from polaris.infra.llm import LLMConfigService, get_llm


@pytest.fixture(autouse=True)
def _clear_settings_cache():
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def _persist(session, provider: LLMProvider, model: str, api_key: str) -> None:
    LLMConfigService(session).save(provider, model, api_key)
    session.flush()


def _underlying(chat):
    """Unwrap RunnableBinding wrappers (which `with_config` returns)."""
    seen = chat
    while hasattr(seen, "bound"):
        seen = seen.bound
    return seen


def test_get_llm_openai_returns_chat_openai(integration_db_session):
    _persist(integration_db_session, LLMProvider.openai, "gpt-4o-mini", "sk-fake-openai-1234567")
    chat = get_llm("orchestrator", session=integration_db_session)
    inner = _underlying(chat)
    assert isinstance(inner, ChatOpenAI)
    assert inner.model_name == "gpt-4o-mini"


def test_get_llm_anthropic_returns_chat_anthropic(integration_db_session):
    _persist(
        integration_db_session,
        LLMProvider.anthropic,
        "claude-sonnet-4-6",
        "sk-ant-fake-1234567890",
    )
    chat = get_llm("agent_conservative", session=integration_db_session)
    inner = _underlying(chat)
    assert isinstance(inner, ChatAnthropic)
    assert inner.model == "claude-sonnet-4-6"


def test_get_llm_gemini_returns_chat_gemini(integration_db_session):
    _persist(
        integration_db_session,
        LLMProvider.gemini,
        "gemini-2.5-flash",
        "AIzaSyFAKE-1234567890",
    )
    chat = get_llm("orchestrator", session=integration_db_session)
    inner = _underlying(chat)
    assert isinstance(inner, ChatGoogleGenerativeAI)


def test_get_llm_uses_config_service_load_or_default(integration_db_session, monkeypatch):
    from datetime import datetime

    from polaris.infra.llm.domain.llm_config import LLMConfig

    fake_cfg = LLMConfig(
        id=1,
        provider=LLMProvider.anthropic,
        model="claude-sonnet-4-6",
        api_key="sk-ant-mock",
        updated_at=datetime.now(UTC),
    )
    spy = MagicMock(return_value=fake_cfg)

    class FakeService:
        def __init__(self, session):
            pass

        load_or_default = spy

    monkeypatch.setattr("polaris.infra.llm.factory.LLMConfigService", FakeService)
    chat = get_llm("test", session=integration_db_session)
    spy.assert_called_once()
    assert isinstance(_underlying(chat), ChatAnthropic)


def test_get_llm_reflects_config_change(integration_db_session):
    _persist(integration_db_session, LLMProvider.openai, "gpt-4o-mini", "sk-fake-1")
    chat1 = get_llm("a", session=integration_db_session)
    assert isinstance(_underlying(chat1), ChatOpenAI)

    _persist(integration_db_session, LLMProvider.anthropic, "claude-sonnet-4-6", "sk-ant-2")
    chat2 = get_llm("a", session=integration_db_session)
    assert isinstance(_underlying(chat2), ChatAnthropic)


def test_get_llm_role_empty_raises(integration_db_session):
    with pytest.raises(ValueError, match="role"):
        get_llm("", session=integration_db_session)


def test_get_llm_role_required_no_default(integration_db_session):
    with pytest.raises(TypeError):
        get_llm(session=integration_db_session)  # type: ignore[call-arg]


def test_get_llm_role_propagated_to_metadata(integration_db_session):
    _persist(
        integration_db_session,
        LLMProvider.anthropic,
        "claude-sonnet-4-6",
        "sk-ant-meta",
    )
    chat = get_llm("agent_conservative", session=integration_db_session)
    md = dict(getattr(chat, "metadata", None) or {})
    assert md.get("function_role") == "agent_conservative"


def test_get_llm_does_not_call_provider(integration_db_session):
    _persist(integration_db_session, LLMProvider.openai, "gpt-4o-mini", "sk-fake-noop")
    with respx.mock(assert_all_called=False) as router:
        get_llm("orchestrator", session=integration_db_session)
        assert router.calls.call_count == 0


def test_get_llm_without_session_persists_bootstrap_config(cli_db, monkeypatch):
    engine, _ = cli_db
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.setenv("LLM_API_KEY", "sk-fake-openai-1234567")
    get_settings.cache_clear()

    get_llm("orchestrator")

    with Session(engine) as session:
        row = session.execute(select(LLMConfigModel)).scalar_one()
    assert row.provider == LLMProvider.openai
    assert row.model == "gpt-4o-mini"
    assert row.api_key == "sk-fake-openai-1234567"


def test_get_llm_unsupported_provider_raises(integration_db_session, monkeypatch):
    from datetime import datetime

    from polaris.infra.llm.domain.llm_config import LLMConfig

    fake_provider = MagicMock()
    fake_provider.value = "future_provider"

    fake_cfg = MagicMock(spec=LLMConfig)
    fake_cfg.provider = fake_provider
    fake_cfg.model = "x"
    fake_cfg.api_key = "y"
    fake_cfg.updated_at = datetime.now(UTC)
    fake_cfg.id = 1

    class FakeService:
        def __init__(self, session):
            pass

        def load_or_default(self):
            return fake_cfg

    monkeypatch.setattr("polaris.infra.llm.factory.LLMConfigService", FakeService)
    with pytest.raises(ValueError, match="not supported"):
        get_llm("test", session=integration_db_session)
