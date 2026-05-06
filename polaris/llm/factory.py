from collections.abc import Callable
from contextlib import nullcontext
from typing import Any

from sqlalchemy.orm import Session

from polaris.db.engine import get_session
from polaris.db.enums import LLMProvider
from polaris.llm.service import LLMConfigService


def _build_openai(
    model: str,
    api_key: str,
    role: str,
) -> Any:
    from langchain_openai import ChatOpenAI

    return ChatOpenAI(
        model=model,
        api_key=api_key,
        tags=[role],
        metadata={"function_role": role},
    )


def _build_anthropic(
    model: str,
    api_key: str,
    role: str,
) -> Any:
    from langchain_anthropic import ChatAnthropic

    return ChatAnthropic(
        model=model,
        api_key=api_key,
        tags=[role],
        metadata={"function_role": role},
    )


def _build_gemini(
    model: str,
    api_key: str,
    role: str,
) -> Any:
    from langchain_google_genai import ChatGoogleGenerativeAI

    return ChatGoogleGenerativeAI(
        model=model,
        google_api_key=api_key,
        tags=[role],
        metadata={"function_role": role},
    )


_PROVIDER_FACTORIES: dict[
    LLMProvider,
    Callable[[str, str, str], Any],
] = {
    LLMProvider.openai: _build_openai,
    LLMProvider.anthropic: _build_anthropic,
    LLMProvider.gemini: _build_gemini,
}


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

    from polaris.llm.budget import BudgetGateCallbackHandler  # lazy: avoid cycle
    from polaris.llm.usage_callback import UsageCallbackHandler  # lazy: avoid cycle

    chat = build(config.model, config.api_key, role)
    return chat.with_config(
        callbacks=[BudgetGateCallbackHandler(), UsageCallbackHandler()],
        tags=[role],
        metadata={
            "function_role": role,
            "provider": config.provider.value,
            "model": config.model,
        },
    )
