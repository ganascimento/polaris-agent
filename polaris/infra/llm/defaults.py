from polaris.infra.db.enums import LLMProvider

_DEFAULTS: dict[LLMProvider, str] = {
    LLMProvider.openai: "gpt-4o-mini",
    LLMProvider.anthropic: "claude-sonnet-4-6",
    LLMProvider.gemini: "gemini-2.5-flash",
}


def default_model_for(provider: LLMProvider) -> str:
    try:
        return _DEFAULTS[provider]
    except KeyError as err:
        raise ValueError(f"no default model for provider {provider}") from err
