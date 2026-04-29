from datetime import date
from decimal import Decimal

import pytest

from polaris.cards.domain.credit_card_purchase import CreditCardPurchase
from polaris.classification import (
    TAXONOMY_VERSION,
    TransactionCategory,
    category_descriptions,
    coerce_category,
    is_valid_category,
)

EXPECTED_ORDER = [
    "housing",
    "food",
    "transport",
    "health",
    "education",
    "leisure_and_personal",
    "subscriptions",
    "debt_and_interest",
    "income",
    "investments",
    "other",
]


def test_taxonomy_has_exactly_11_members():
    assert len(list(TransactionCategory)) == 11


def test_taxonomy_member_order_matches_prd():
    actual = [m.value for m in TransactionCategory]
    assert actual == EXPECTED_ORDER


def test_taxonomy_values_are_lowercase_snake():
    for m in TransactionCategory:
        assert m.value == m.value.lower()
        assert " " not in m.value
        assert "-" not in m.value


def test_is_valid_category_accepts_all_11():
    for m in TransactionCategory:
        assert is_valid_category(m.value) is True


def test_is_valid_category_rejects_uppercase():
    assert is_valid_category("HOUSING") is False


def test_is_valid_category_rejects_unknown():
    assert is_valid_category("nonsense") is False


def test_is_valid_category_rejects_empty_string():
    assert is_valid_category("") is False


def test_is_valid_category_rejects_whitespace_padded():
    assert is_valid_category("housing ") is False
    assert is_valid_category(" housing") is False


def test_coerce_category_returns_enum_for_valid():
    assert coerce_category("housing") is TransactionCategory.housing
    assert coerce_category("food") is TransactionCategory.food
    assert coerce_category("debt_and_interest") is TransactionCategory.debt_and_interest


def test_coerce_category_returns_default_for_none():
    assert coerce_category(None) is TransactionCategory.other


def test_coerce_category_returns_default_for_empty_string():
    assert coerce_category("") is TransactionCategory.other


def test_coerce_category_raises_for_invalid():
    with pytest.raises(ValueError) as excinfo:
        coerce_category("nonsense")
    msg = str(excinfo.value)
    assert "nonsense" in msg
    for m in TransactionCategory:
        assert m.value in msg


def test_coerce_category_raises_for_uppercase():
    with pytest.raises(ValueError) as excinfo:
        coerce_category("HOUSING")
    assert "HOUSING" in str(excinfo.value)


def test_coerce_category_respects_custom_default():
    assert coerce_category(None, default=TransactionCategory.food) is TransactionCategory.food
    assert (
        coerce_category("", default=TransactionCategory.investments)
        is TransactionCategory.investments
    )


def test_category_descriptions_has_entry_for_every_member():
    descriptions = category_descriptions()
    assert set(descriptions.keys()) == set(TransactionCategory)
    assert len(descriptions) == 11


def test_category_descriptions_in_english_non_empty():
    descriptions = category_descriptions()
    for member, text in descriptions.items():
        assert isinstance(text, str)
        assert text.strip() != ""


def test_taxonomy_version_is_one():
    assert TAXONOMY_VERSION == 1


def _purchase(**overrides) -> CreditCardPurchase:
    defaults = dict(
        id=None,
        card_id="card-1",
        description="iPhone",
        purchase_date=date(2026, 1, 10),
        total_value=Decimal("1000"),
        monthly_value=Decimal("1000"),
        installments_total=1,
        first_installment_month="2026-01",
        last_installment_month="2026-01",
        subscription_subcategory=None,
    )
    defaults.update(overrides)
    return CreditCardPurchase(**defaults)


def test_purchase_post_init_rejects_invalid_category():
    with pytest.raises(ValueError):
        _purchase(category="bogus")


def test_purchase_post_init_accepts_default_other():
    p = _purchase()
    assert p.category == "other"
