from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from pydantic import ValidationError

from polaris.tools._schemas.analysis import (
    EvaluatePurchaseInput,
    GetRecentDecisionsInput,
)


def test_evaluate_purchase_minimal_input():
    e = EvaluatePurchaseInput(description="iPhone 15", total_value=Decimal("8000"))
    assert e.installments == 1
    assert e.installment_value is None


def test_evaluate_purchase_total_value_must_be_positive():
    with pytest.raises(ValidationError):
        EvaluatePurchaseInput(description="x", total_value=Decimal("0"))


def test_evaluate_purchase_description_strip():
    e = EvaluatePurchaseInput(description="  notebook  ", total_value=Decimal("5000"))
    assert e.description == "notebook"


def test_evaluate_purchase_description_empty_after_strip():
    with pytest.raises(ValidationError):
        EvaluatePurchaseInput(description="   ", total_value=Decimal("100"))


def test_evaluate_purchase_installments_range():
    EvaluatePurchaseInput(description="x", total_value=Decimal("100"), installments=120)
    with pytest.raises(ValidationError):
        EvaluatePurchaseInput(description="x", total_value=Decimal("100"), installments=121)
    with pytest.raises(ValidationError):
        EvaluatePurchaseInput(description="x", total_value=Decimal("100"), installments=0)


def test_evaluate_purchase_total_value_coerce_from_string():
    e = EvaluatePurchaseInput(description="x", total_value="8000.50")
    assert e.total_value == Decimal("8000.50")


def test_evaluate_purchase_total_value_string_invalid():
    with pytest.raises(ValidationError):
        EvaluatePurchaseInput(description="x", total_value="not a number")


def test_evaluate_purchase_intended_date_optional():
    e = EvaluatePurchaseInput(
        description="x", total_value=Decimal("100"), intended_date=date(2026, 6, 1)
    )
    assert e.intended_date == date(2026, 6, 1)


def test_evaluate_purchase_user_intent_max_length():
    with pytest.raises(ValidationError):
        EvaluatePurchaseInput(description="x", total_value=Decimal("100"), user_intent="x" * 501)


def test_evaluate_purchase_extra_forbid():
    with pytest.raises(ValidationError):
        EvaluatePurchaseInput.model_validate(
            {"description": "x", "total_value": "100", "extra_field": "no"}
        )


def test_get_recent_decisions_default_limit():
    g = GetRecentDecisionsInput()
    assert g.limit == 10
    assert g.recommendation is None


def test_get_recent_decisions_limit_range():
    GetRecentDecisionsInput(limit=50)
    with pytest.raises(ValidationError):
        GetRecentDecisionsInput(limit=51)
    with pytest.raises(ValidationError):
        GetRecentDecisionsInput(limit=0)


def test_get_recent_decisions_recommendation_enum():
    GetRecentDecisionsInput(recommendation="proceed")
    with pytest.raises(ValidationError):
        GetRecentDecisionsInput(recommendation="favorable")  # old name


def test_get_recent_decisions_extra_forbid():
    with pytest.raises(ValidationError):
        GetRecentDecisionsInput.model_validate({"limit": 10, "extra": "no"})
