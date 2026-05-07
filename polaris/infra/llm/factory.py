from collections.abc import Callable
from contextlib import nullcontext
from typing import Any

from langchain_core.callbacks import BaseCallbackHandler
from sqlalchemy.orm import Session

from polaris.infra.db.engine import get_session
from polaris.infra.db.enums import LLMProvider
from polaris.infra.llm.service import LLMConfigService

# Callbacks and metadata MUST be passed to the chat-model constructor (not via
# `.with_config(...)`). LangChain's `bind_tools` produces a fresh RunnableBinding
# that drops both `with_config`-attached callbacks and metadata, so the
# orchestrator's `get_llm(...).bind_tools(...)` would otherwise lose the budget
# gate and usage recording entirely. Constructor-level wiring survives.


def _build_openai(
    model: str,
    api_key: str,
    role: str,
    callbacks: list[BaseCallbackHandler],
    metadata: dict[str, Any],
) -> Any:
    from langchain_openai import ChatOpenAI

    return ChatOpenAI(
        model=model,
        api_key=api_key,
        tags=[role],
        metadata=metadata,
        callbacks=callbacks,
    )


def _build_anthropic(
    model: str,
    api_key: str,
    role: str,
    callbacks: list[BaseCallbackHandler],
    metadata: dict[str, Any],
) -> Any:
    from langchain_anthropic import ChatAnthropic

    return ChatAnthropic(
        model=model,
        api_key=api_key,
        tags=[role],
        metadata=metadata,
        callbacks=callbacks,
    )


def _build_gemini(
    model: str,
    api_key: str,
    role: str,
    callbacks: list[BaseCallbackHandler],
    metadata: dict[str, Any],
) -> Any:
    from langchain_google_genai import ChatGoogleGenerativeAI

    return ChatGoogleGenerativeAI(
        model=model,
        google_api_key=api_key,
        tags=[role],
        metadata=metadata,
        callbacks=callbacks,
    )


_PROVIDER_FACTORIES: dict[
    LLMProvider,
    Callable[[str, str, str, list[BaseCallbackHandler], dict[str, Any]], Any],
] = {
    LLMProvider.openai: _build_openai,
    LLMProvider.anthropic: _build_anthropic,
    LLMProvider.gemini: _build_gemini,
}


def get_active_provider(*, session: Session | None = None) -> LLMProvider:
    """Return the currently configured provider without instantiating a chat
    model. Used by call sites that want to inject provider-specific kwargs
    (e.g. Anthropic prompt-cache breakpoints) alongside `get_llm()`."""
    owns_session = session is None
    ctx = get_session() if session is None else nullcontext(session)
    with ctx as effective_session:
        config = LLMConfigService(effective_session).load_or_default()
        if owns_session:
            effective_session.commit()
    return config.provider


def get_llm(role: str, *, session: Session | None = None) -> Any:
    if not role:
        raise ValueError("role must not be empty")
    owns_session = session is None
    if session is None:
        ctx = get_session()
    else:
        ctx = nullcontext(session)
    with ctx as effective_session:
        config = LLMConfigService(effective_session).load_or_default()
        if owns_session:
            effective_session.commit()
    try:
        build = _PROVIDER_FACTORIES[config.provider]
    except KeyError as err:
        raise ValueError(f"provider {config.provider} not supported by get_llm") from err

    from polaris.infra.llm.budget import BudgetGateCallbackHandler  # lazy: avoid cycle
    from polaris.infra.llm.usage_callback import UsageCallbackHandler  # lazy: avoid cycle

    callbacks: list[BaseCallbackHandler] = [
        BudgetGateCallbackHandler(),
        UsageCallbackHandler(),
    ]
    metadata = {
        "function_role": role,
        "provider": config.provider.value,
        "model": config.model,
    }
    return build(config.model, config.api_key, role, callbacks, metadata)
