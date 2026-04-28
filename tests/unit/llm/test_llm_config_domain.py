from datetime import datetime, timezone

import pytest

from polaris.db.enums import LLMProvider
from polaris.llm.domain.llm_config import LLMConfig


def _now() -> datetime:
    return datetime.now(timezone.utc)


def test_llm_config_valid_construction():
    cfg = LLMConfig(
        id=1,
        provider=LLMProvider.anthropic,
        model="claude-sonnet-4-6",
        api_key="sk-fake",
        updated_at=_now(),
    )
    assert cfg.provider == LLMProvider.anthropic
    assert cfg.model == "claude-sonnet-4-6"
    assert cfg.api_key == "sk-fake"


def test_llm_config_id_must_be_one():
    with pytest.raises(ValueError, match="must be 1"):
        LLMConfig(id=0, provider=LLMProvider.anthropic, model="m", api_key="k", updated_at=_now())
    with pytest.raises(ValueError, match="must be 1"):
        LLMConfig(id=2, provider=LLMProvider.anthropic, model="m", api_key="k", updated_at=_now())


def test_llm_config_model_not_empty():
    with pytest.raises(ValueError, match="model"):
        LLMConfig(id=1, provider=LLMProvider.anthropic, model="", api_key="k", updated_at=_now())


def test_llm_config_api_key_not_empty():
    with pytest.raises(ValueError, match="api_key"):
        LLMConfig(id=1, provider=LLMProvider.anthropic, model="m", api_key="", updated_at=_now())
