from datetime import date
from decimal import Decimal

import pytest

from polaris.cards.domain.credit_card_purchase import CreditCardPurchase
from polaris.cards.domain.exceptions import InvalidPurchaseError


def _make(**overrides) -> CreditCardPurchase:
    defaults = dict(
        id=None,
        card_id="card-1",
        description="iPhone 15",
        purchase_date=date(2026, 1, 10),
        total_value=Decimal("6000"),
        monthly_value=Decimal("500"),
        installments_total=12,
        first_installment_month="2026-01",
        last_installment_month="2026-12",
        subscription_subcategory=None,
    )
    defaults.update(overrides)
    return CreditCardPurchase(**defaults)


class TestPostInit:
    def test_rejects_empty_description(self):
        with pytest.raises(InvalidPurchaseError, match="description"):
            _make(description="   ")

    def test_strips_description(self):
        p = _make(description="  iPhone 15  ")
        assert p.description == "iPhone 15"

    def test_rejects_zero_installments(self):
        with pytest.raises(InvalidPurchaseError, match="installments_total"):
            _make(installments_total=0)

    def test_rejects_negative_monthly_value(self):
        with pytest.raises(InvalidPurchaseError, match="monthly_value"):
            _make(monthly_value=Decimal("-100"))

    def test_rejects_zero_total_value(self):
        with pytest.raises(InvalidPurchaseError, match="total_value"):
            _make(total_value=Decimal("0"))

    def test_rejects_first_after_last_installment(self):
        with pytest.raises(InvalidPurchaseError, match="first_installment_month"):
            _make(first_installment_month="2026-12", last_installment_month="2026-01")


class TestUpdateLastInstallmentMonth:
    def test_returns_true_on_change(self):
        p = _make(last_installment_month="2026-12")
        assert p.update_last_installment_month("2027-01") is True
        assert p.last_installment_month == "2027-01"

    def test_returns_false_on_same_value(self):
        p = _make(last_installment_month="2026-12")
        assert p.update_last_installment_month("2026-12") is False

    def test_rejects_value_before_first(self):
        p = _make(first_installment_month="2026-06", last_installment_month="2026-12")
        with pytest.raises(InvalidPurchaseError, match="cannot be before"):
            p.update_last_installment_month("2026-03")
