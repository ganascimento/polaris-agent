from unittest.mock import MagicMock, patch

import pytest

from polaris.classification import (
    ClassificationResult,
    FewShotExample,
    TransactionCategory,
    TransactionClassifier,
)
from polaris.classification._llm_classifier import _LLMClassifierOutput
from polaris.db.enums import LLMProvider
from polaris.llm import BudgetExceededError, LLMConfigService, StructuredOutputError


@pytest.fixture(autouse=True)
def _seed_llm_config(integration_db_session):
    LLMConfigService(integration_db_session).save(
        LLMProvider.openai, "gpt-4o-mini", "sk-fake-1234567"
    )
    integration_db_session.flush()
    yield


# ---------------------------------------------------------------------------
# Happy path
# ---------------------------------------------------------------------------


def test_classify_happy_path(integration_db_session):
    output = _LLMClassifierOutput(category=TransactionCategory.housing, confidence="high")
    with patch(
        "polaris.classification.service.structured_output", return_value=output
    ) as struct_mock:
        result = TransactionClassifier(integration_db_session).classify("Aluguel apto")
    assert isinstance(result, ClassificationResult)
    assert result.category is TransactionCategory.housing
    assert result.confidence == "high"
    assert result.description_normalized == "aluguel apto"
    assert result.source == "llm"
    struct_mock.assert_called_once()


def test_classify_normalizes_description_in_result(integration_db_session):
    output = _LLMClassifierOutput(category=TransactionCategory.transport, confidence="medium")
    with patch("polaris.classification.service.structured_output", return_value=output):
        result = TransactionClassifier(integration_db_session).classify("Uber Trip 3/12")
    assert result.description_normalized == "uber trip"


# ---------------------------------------------------------------------------
# Few-shot wiring
# ---------------------------------------------------------------------------


def test_classify_few_shot_passed_to_prompt(integration_db_session):
    output = _LLMClassifierOutput(category=TransactionCategory.transport, confidence="high")
    examples = [
        FewShotExample(description="uber pool", category=TransactionCategory.transport),
        FewShotExample(description="metro card", category=TransactionCategory.transport),
    ]
    with patch(
        "polaris.classification.service.structured_output", return_value=output
    ) as struct_mock:
        TransactionClassifier(integration_db_session).classify("Uber Trip", few_shot=examples)
    messages = struct_mock.call_args.args[2]
    human = messages[1].content
    assert "Examples" in human
    assert '"uber pool" → transport' in human
    assert '"metro card" → transport' in human


def test_classify_no_few_shot_omits_block(integration_db_session):
    output = _LLMClassifierOutput(category=TransactionCategory.food, confidence="high")
    with patch(
        "polaris.classification.service.structured_output", return_value=output
    ) as struct_mock:
        TransactionClassifier(integration_db_session).classify("Padaria")
    human = struct_mock.call_args.args[2][1].content
    assert "Examples" not in human


def test_classify_empty_few_shot_omits_block(integration_db_session):
    output = _LLMClassifierOutput(category=TransactionCategory.food, confidence="high")
    with patch(
        "polaris.classification.service.structured_output", return_value=output
    ) as struct_mock:
        TransactionClassifier(integration_db_session).classify("Padaria", few_shot=[])
    human = struct_mock.call_args.args[2][1].content
    assert "Examples" not in human


# ---------------------------------------------------------------------------
# Function role + LLM wiring
# ---------------------------------------------------------------------------


def test_classify_uses_canonical_function_role(integration_db_session):
    output = _LLMClassifierOutput(category=TransactionCategory.food, confidence="high")
    with (
        patch("polaris.classification.service.structured_output", return_value=output),
        patch("polaris.classification.service.get_llm") as get_llm_mock,
    ):
        get_llm_mock.return_value = MagicMock()
        TransactionClassifier(integration_db_session).classify("Padaria")
    args, kwargs = get_llm_mock.call_args
    assert args[0] == "transaction_classifier"
    assert kwargs.get("session") is integration_db_session


def test_classify_uses_taxonomy_in_prompt(integration_db_session):
    output = _LLMClassifierOutput(category=TransactionCategory.food, confidence="high")
    with patch(
        "polaris.classification.service.structured_output", return_value=output
    ) as struct_mock:
        TransactionClassifier(integration_db_session).classify("Padaria")
    system = struct_mock.call_args.args[2][0].content
    for cat in TransactionCategory:
        assert cat.value in system
    assert "rent" in system.lower()


# ---------------------------------------------------------------------------
# Error handling — fallback / propagation
# ---------------------------------------------------------------------------


def test_classify_structured_output_error_falls_back_to_other(integration_db_session):
    err = StructuredOutputError("x", attempts=3, last_error=None, schema=_LLMClassifierOutput)
    with patch("polaris.classification.service.structured_output", side_effect=err):
        result = TransactionClassifier(integration_db_session).classify("Mistério")
    assert result.category is TransactionCategory.other
    assert result.confidence == "low"
    assert result.description_normalized == "mistério"
    assert result.source == "fallback"


def test_classify_budget_exceeded_propagates(integration_db_session):
    from datetime import date
    from decimal import Decimal

    err = BudgetExceededError(
        current_spend=Decimal("6"),
        budget=Decimal("5"),
        month=date(2026, 4, 1),
        reset_date=date(2026, 5, 1),
    )
    with patch("polaris.classification.service.structured_output", side_effect=err):
        with pytest.raises(BudgetExceededError):
            TransactionClassifier(integration_db_session).classify("Algo")


def test_classify_empty_description_skips_llm(integration_db_session):
    with (
        patch("polaris.classification.service.structured_output") as struct_mock,
        patch("polaris.classification.service.get_llm") as get_llm_mock,
    ):
        result = TransactionClassifier(integration_db_session).classify("")
    assert result.category is TransactionCategory.other
    assert result.confidence == "low"
    assert result.description_normalized == ""
    assert result.source == "fallback"
    struct_mock.assert_not_called()
    get_llm_mock.assert_not_called()


def test_classify_whitespace_only_description_skips_llm(integration_db_session):
    with (
        patch("polaris.classification.service.structured_output") as struct_mock,
        patch("polaris.classification.service.get_llm") as get_llm_mock,
    ):
        result = TransactionClassifier(integration_db_session).classify("   ")
    assert result.source == "fallback"
    struct_mock.assert_not_called()
    get_llm_mock.assert_not_called()
