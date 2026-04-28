import pytest

from polaris.config import get_settings
from polaris.db.enums import LLMProvider
from polaris.llm import (
    BudgetGateCallbackHandler,
    LLMConfigService,
    UsageCallbackHandler,
    get_llm,
)


@pytest.fixture(autouse=True)
def _clear_settings_cache():
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def _persist(session, provider: LLMProvider, model: str, api_key: str) -> None:
    LLMConfigService(session).save(provider, model, api_key)
    session.flush()


def _callbacks(chat) -> list:
    cfg = getattr(chat, "config", None)
    if cfg is not None:
        return list(cfg.get("callbacks") or [])
    return list(getattr(chat, "callbacks", None) or [])


def test_get_llm_attaches_both_callbacks_in_order(integration_db_session):
    _persist(integration_db_session, LLMProvider.anthropic, "claude-sonnet-4-6", "sk-ant")
    chat = get_llm("orch", session=integration_db_session)
    cbs = _callbacks(chat)
    assert len(cbs) == 2
    assert isinstance(cbs[0], BudgetGateCallbackHandler)
    assert isinstance(cbs[1], UsageCallbackHandler)


def test_get_llm_each_call_creates_new_callback_instances(integration_db_session):
    _persist(integration_db_session, LLMProvider.anthropic, "claude-sonnet-4-6", "sk-ant")
    chat_a = get_llm("orch", session=integration_db_session)
    chat_b = get_llm("orch", session=integration_db_session)
    a = _callbacks(chat_a)
    b = _callbacks(chat_b)
    assert id(a[0]) != id(b[0])
    assert id(a[1]) != id(b[1])


def test_get_llm_metadata_unchanged_by_budget_addition(integration_db_session):
    _persist(integration_db_session, LLMProvider.anthropic, "claude-sonnet-4-6", "sk-ant")
    chat = get_llm("orch", session=integration_db_session)
    md = dict(chat.config.get("metadata") or {})
    assert md["function_role"] == "orch"
    assert md["provider"] == "anthropic"
    assert md["model"] == "claude-sonnet-4-6"
