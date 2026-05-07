import pytest

from polaris.infra.config import get_settings
from polaris.infra.db.enums import LLMProvider
from polaris.infra.llm import LLMConfigService, UsageCallbackHandler, get_llm


@pytest.fixture(autouse=True)
def _clear_settings_cache():
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def _persist(session, provider: LLMProvider, model: str, api_key: str) -> None:
    LLMConfigService(session).save(provider, model, api_key)
    session.flush()


def _get_callbacks(chat) -> list:
    cfg = getattr(chat, "config", None)
    if cfg is not None:
        return list(cfg.get("callbacks") or [])
    return list(getattr(chat, "callbacks", None) or [])


def _get_metadata(chat) -> dict:
    cfg = getattr(chat, "config", None)
    if cfg is not None:
        return dict(cfg.get("metadata") or {})
    return dict(getattr(chat, "metadata", None) or {})


def test_get_llm_attaches_usage_callback(integration_db_session):
    _persist(integration_db_session, LLMProvider.anthropic, "claude-sonnet-4-6", "sk-ant-x")
    chat = get_llm("orchestrator", session=integration_db_session)
    callbacks = _get_callbacks(chat)
    assert any(isinstance(c, UsageCallbackHandler) for c in callbacks)


def test_get_llm_attaches_one_callback_per_call(integration_db_session):
    _persist(integration_db_session, LLMProvider.anthropic, "claude-sonnet-4-6", "sk-ant-y")
    chat_a = get_llm("orchestrator", session=integration_db_session)
    chat_b = get_llm("orchestrator", session=integration_db_session)
    handler_a = next(c for c in _get_callbacks(chat_a) if isinstance(c, UsageCallbackHandler))
    handler_b = next(c for c in _get_callbacks(chat_b) if isinstance(c, UsageCallbackHandler))
    assert id(handler_a) != id(handler_b)


def test_get_llm_metadata_includes_provider_and_model(integration_db_session):
    _persist(integration_db_session, LLMProvider.anthropic, "claude-sonnet-4-6", "sk-ant-z")
    chat = get_llm("orchestrator", session=integration_db_session)
    md = _get_metadata(chat)
    assert md.get("function_role") == "orchestrator"
    assert md.get("provider") == "anthropic"
    assert md.get("model") == "claude-sonnet-4-6"


def test_callbacks_and_metadata_survive_bind_tools(integration_db_session):
    """Regression: `.with_config(...)` was being silently dropped by `bind_tools`,
    leaving the orchestrator without the budget gate or usage recording. Wiring
    must live on the chat-model constructor so the inner bound model retains it."""
    from langchain_core.tools import tool

    _persist(integration_db_session, LLMProvider.anthropic, "claude-sonnet-4-6", "sk-ant-bt")

    @tool
    def _dummy(x: str) -> str:
        """noop"""
        return x

    chat = get_llm("orchestrator", session=integration_db_session)
    bound = chat.bind_tools([_dummy])

    inner = getattr(bound, "bound", bound)
    cbs = list(getattr(inner, "callbacks", None) or [])
    md = dict(getattr(inner, "metadata", None) or {})

    assert any(isinstance(c, UsageCallbackHandler) for c in cbs)
    assert md.get("function_role") == "orchestrator"
    assert md.get("provider") == "anthropic"
    assert md.get("model") == "claude-sonnet-4-6"
