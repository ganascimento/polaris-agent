import pytest

from polaris.infra.db.enums import LLMProvider
from polaris.infra.llm.defaults import default_model_for


def test_default_model_for_openai():
    assert default_model_for(LLMProvider.openai) == "gpt-4o-mini"


def test_default_model_for_anthropic():
    assert default_model_for(LLMProvider.anthropic) == "claude-sonnet-4-6"


def test_default_model_for_gemini():
    assert default_model_for(LLMProvider.gemini) == "gemini-2.5-flash"


def test_default_model_for_unknown_raises():
    with pytest.raises(ValueError, match="no default model"):
        default_model_for("foo")  # type: ignore[arg-type]
