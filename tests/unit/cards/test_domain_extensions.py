"""Unit tests for CreditCard.disable + CreditCardPurchase.installments_remaining/paid."""

from datetime import date, datetime
from decimal import Decimal

import pytest

from polaris.cards.domain.credit_card import CreditCard
from polaris.cards.domain.credit_card_purchase import CreditCardPurchase
from polaris.cards.domain.exceptions import CardAlreadyDisabledError
from polaris.infra.db.enums import CreditCardBrand


def _card(active: bool = True) -> CreditCard:
    return CreditCard(
        id="c1",
        nickname="Nubank",
        last_four_digits="1234",
        brand=CreditCardBrand.visa,
        closing_day=10,
        active=active,
    )


def _purchase(*, last: str, total: int = 6) -> CreditCardPurchase:
    return CreditCardPurchase(
        id="p1",
        card_id="c1",
        description="Notebook",
        purchase_date=date(2026, 1, 10),
        total_value=Decimal("3000"),
        monthly_value=Decimal("500"),
        installments_total=total,
        first_installment_month="2026-01",
        last_installment_month=last,
        subscription_subcategory=None,
    )


def test_credit_card_disable_mutates_active() -> None:
    card = _card(active=True)
    card.disable(now=datetime(2026, 4, 30))
    assert card.active is False


def test_credit_card_disable_idempotent_raises() -> None:
    card = _card(active=False)
    with pytest.raises(CardAlreadyDisabledError):
        card.disable(now=datetime(2026, 4, 30))


def test_credit_card_is_active() -> None:
    assert _card(active=True).is_active() is True
    assert _card(active=False).is_active() is False


def test_purchase_installments_remaining_current_month() -> None:
    p = _purchase(last="2026-04", total=4)
    assert p.installments_remaining(current_month="2026-04") == 1


def test_purchase_installments_remaining_future() -> None:
    p = _purchase(last="2026-06", total=6)
    assert p.installments_remaining(current_month="2026-04") == 3


def test_purchase_installments_remaining_past() -> None:
    p = _purchase(last="2026-02", total=2)
    assert p.installments_remaining(current_month="2026-04") == 0


def test_purchase_installments_paid() -> None:
    p = _purchase(last="2026-06", total=6)
    assert p.installments_paid(current_month="2026-04") == 3
    assert p.installments_paid(current_month="2026-06") == 5
    assert p.installments_paid(current_month="2026-12") == 6


def test_purchase_installments_paid_before_first_month_is_zero() -> None:
    p = _purchase(last="2026-06", total=6)
    assert p.installments_remaining(current_month="2025-12") == 6
    assert p.installments_paid(current_month="2025-12") == 0


def test_purchase_installments_remaining_year_boundary() -> None:
    p = _purchase(last="2027-01", total=10)
    assert p.installments_remaining(current_month="2026-04") == 10
