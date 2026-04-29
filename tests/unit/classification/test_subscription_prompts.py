import pytest
from pydantic import ValidationError

from polaris.classification.subscription import (
    _LLMSubscriptionOutput,
    build_subscription_human_prompt,
    build_subscription_system_prompt,
)
from polaris.db.enums import SubscriptionSubcategory

# ---------------------------------------------------------------------------
# _LLMSubscriptionOutput
# ---------------------------------------------------------------------------


def test_llm_subscription_output_accepts_valid():
    out = _LLMSubscriptionOutput.model_validate(
        {"is_subscription": True, "subcategory": "streaming", "confidence": "high"}
    )
    assert out.is_subscription is True
    assert out.subcategory is SubscriptionSubcategory.streaming
    assert out.confidence == "high"


def test_llm_subscription_output_accepts_subscription_with_null_subcategory():
    out = _LLMSubscriptionOutput.model_validate(
        {"is_subscription": True, "subcategory": None, "confidence": "low"}
    )
    assert out.is_subscription is True
    assert out.subcategory is None


def test_llm_subscription_output_accepts_false_with_null():
    out = _LLMSubscriptionOutput.model_validate(
        {"is_subscription": False, "subcategory": None, "confidence": "high"}
    )
    assert out.is_subscription is False
    assert out.subcategory is None


def test_llm_subscription_output_rejects_unknown_subcategory():
    with pytest.raises(ValidationError):
        _LLMSubscriptionOutput.model_validate(
            {"is_subscription": True, "subcategory": "movies", "confidence": "high"}
        )


def test_llm_subscription_output_rejects_uppercase_subcategory():
    with pytest.raises(ValidationError):
        _LLMSubscriptionOutput.model_validate(
            {"is_subscription": True, "subcategory": "STREAMING", "confidence": "high"}
        )


def test_llm_subscription_output_rejects_extra_fields():
    with pytest.raises(ValidationError):
        _LLMSubscriptionOutput.model_validate(
            {
                "is_subscription": True,
                "subcategory": "streaming",
                "confidence": "high",
                "extra": "x",
            }
        )


def test_llm_subscription_output_rejects_invalid_confidence():
    with pytest.raises(ValidationError):
        _LLMSubscriptionOutput.model_validate(
            {"is_subscription": True, "subcategory": "saas", "confidence": "VERY"}
        )


# ---------------------------------------------------------------------------
# Prompts
# ---------------------------------------------------------------------------


def test_build_subscription_system_prompt_includes_all_6_subcategories():
    prompt = build_subscription_system_prompt()
    for sub in SubscriptionSubcategory:
        assert sub.value in prompt


def test_build_subscription_system_prompt_includes_design_rules():
    prompt = build_subscription_system_prompt()
    # Rule 1 — not a subscription → false + null
    assert "is_subscription=false" in prompt
    assert "subcategory=null" in prompt
    # Rule 2 — `other` for legitimate but unbucketed
    assert "`other`" in prompt
    # Confidence levels
    assert "high" in prompt
    assert "medium" in prompt
    assert "low" in prompt


def test_build_subscription_system_prompt_in_english():
    prompt = build_subscription_system_prompt().lower()
    assert "categoria" not in prompt
    assert "deve" not in prompt


def test_build_subscription_system_prompt_is_deterministic():
    assert build_subscription_system_prompt() == build_subscription_system_prompt()


def test_build_subscription_human_prompt_includes_description():
    prompt = build_subscription_human_prompt("netflix.com")
    assert "netflix.com" in prompt
    assert "Classify the following:" in prompt
