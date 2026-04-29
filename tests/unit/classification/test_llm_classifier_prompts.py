import pytest
from pydantic import ValidationError

from polaris.classification._llm_classifier import (
    FewShotExample,
    _LLMClassifierOutput,
    build_human_prompt,
    build_system_prompt,
)
from polaris.classification.taxonomy import TransactionCategory

# ---------------------------------------------------------------------------
# _LLMClassifierOutput Pydantic schema
# ---------------------------------------------------------------------------


def test_llm_classifier_output_validates_taxonomy():
    output = _LLMClassifierOutput.model_validate({"category": "housing", "confidence": "high"})
    assert output.category is TransactionCategory.housing
    assert output.confidence == "high"


def test_llm_classifier_output_rejects_uppercase_category():
    with pytest.raises(ValidationError):
        _LLMClassifierOutput.model_validate({"category": "HOUSING", "confidence": "high"})


def test_llm_classifier_output_rejects_invalid_confidence():
    with pytest.raises(ValidationError):
        _LLMClassifierOutput.model_validate({"category": "housing", "confidence": "VERY_HIGH"})


def test_llm_classifier_output_rejects_extra_fields():
    with pytest.raises(ValidationError):
        _LLMClassifierOutput.model_validate(
            {"category": "housing", "confidence": "high", "explanation": "..."}
        )


def test_llm_classifier_output_rejects_null_category():
    with pytest.raises(ValidationError):
        _LLMClassifierOutput.model_validate({"category": None, "confidence": "high"})


def test_llm_classifier_output_rejects_missing_confidence():
    with pytest.raises(ValidationError):
        _LLMClassifierOutput.model_validate({"category": "housing"})


# ---------------------------------------------------------------------------
# FewShotExample
# ---------------------------------------------------------------------------


def test_few_shot_example_is_frozen():
    ex = FewShotExample(description="netflix", category=TransactionCategory.subscriptions)
    with pytest.raises(ValidationError):
        ex.description = "spotify"  # type: ignore[misc]


def test_few_shot_example_accepts_valid_fields():
    ex = FewShotExample(description="uber trip", category=TransactionCategory.transport)
    assert ex.description == "uber trip"
    assert ex.category is TransactionCategory.transport


def test_few_shot_example_rejects_invalid_category():
    with pytest.raises(ValidationError):
        FewShotExample(description="x", category="bogus")  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# Prompts
# ---------------------------------------------------------------------------


def test_build_system_prompt_includes_all_11_categories():
    prompt = build_system_prompt()
    for cat in TransactionCategory:
        assert cat.value in prompt


def test_build_system_prompt_includes_design_rules():
    prompt = build_system_prompt()
    # Rule 1 — flat
    assert "flat" in prompt
    # Rule 2 — debt_and_interest is interest, not installments
    assert "debt_and_interest" in prompt
    assert "Installment" in prompt or "installment" in prompt
    # Rule 3 — mortgage / housing
    assert "Mortgage" in prompt or "mortgage" in prompt
    assert "housing" in prompt
    # Rule 5 — other is last resort
    assert "last resort" in prompt
    # Includes housing description
    assert "rent" in prompt.lower()


def test_build_system_prompt_in_english():
    prompt = build_system_prompt().lower()
    # Heuristic: avoid pt-BR very common words
    assert "categoria" not in prompt
    assert "deve" not in prompt


def test_build_system_prompt_is_deterministic():
    assert build_system_prompt() == build_system_prompt()


def test_build_human_prompt_without_few_shot():
    prompt = build_human_prompt("aluguel apto", few_shot=None)
    assert "aluguel apto" in prompt
    assert "Examples" not in prompt


def test_build_human_prompt_with_empty_few_shot_omits_block():
    prompt = build_human_prompt("aluguel apto", few_shot=[])
    assert "Examples" not in prompt


def test_build_human_prompt_with_few_shot_includes_examples():
    examples = [
        FewShotExample(description="uber trip", category=TransactionCategory.transport),
        FewShotExample(description="netflix", category=TransactionCategory.subscriptions),
    ]
    prompt = build_human_prompt("aluguel apto", few_shot=examples)
    assert "Examples" in prompt
    assert '"uber trip" → transport' in prompt
    assert '"netflix" → subscriptions' in prompt
    # Order preserved
    assert prompt.find("uber trip") < prompt.find("netflix")
    # Final classify line still there
    assert "Classify the following: aluguel apto" in prompt
