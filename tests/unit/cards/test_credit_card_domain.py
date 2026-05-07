import pytest

from polaris.cards.domain.credit_card import CreditCard
from polaris.cards.domain.exceptions import (
    CardClosingDayAlreadySetError,
    InvalidCreditCardError,
)
from polaris.infra.db.enums import CreditCardBrand


def _make(**overrides) -> CreditCard:
    defaults = dict(
        id=None,
        nickname="Personal",
        last_four_digits="1234",
        brand=CreditCardBrand.visa,
        closing_day=10,
        active=True,
    )
    defaults.update(overrides)
    return CreditCard(**defaults)


class TestPostInit:
    def test_rejects_empty_nickname(self):
        with pytest.raises(InvalidCreditCardError, match="nickname"):
            _make(nickname="   ")

    def test_strips_nickname(self):
        c = _make(nickname="  Personal  ")
        assert c.nickname == "Personal"

    def test_rejects_non_numeric_last_four(self):
        with pytest.raises(InvalidCreditCardError, match="last_four_digits"):
            _make(last_four_digits="12a4")

    def test_rejects_short_last_four(self):
        with pytest.raises(InvalidCreditCardError, match="last_four_digits"):
            _make(last_four_digits="123")

    def test_rejects_long_last_four(self):
        with pytest.raises(InvalidCreditCardError, match="last_four_digits"):
            _make(last_four_digits="12345")

    def test_allows_null_last_four(self):
        c = _make(last_four_digits=None)
        assert c.last_four_digits is None

    def test_rejects_closing_day_zero(self):
        with pytest.raises(InvalidCreditCardError, match="closing_day"):
            _make(closing_day=0)

    def test_rejects_closing_day_above_31(self):
        with pytest.raises(InvalidCreditCardError, match="closing_day"):
            _make(closing_day=32)

    def test_allows_null_closing_day(self):
        c = _make(closing_day=None)
        assert c.closing_day is None


class TestSetClosingDay:
    def test_sets_when_currently_null(self):
        c = _make(closing_day=None)
        assert c.set_closing_day(15) is True
        assert c.closing_day == 15

    def test_idempotent_same_value(self):
        c = _make(closing_day=10)
        assert c.set_closing_day(10) is False
        assert c.closing_day == 10

    def test_raises_on_change(self):
        c = _make(closing_day=10)
        with pytest.raises(CardClosingDayAlreadySetError):
            c.set_closing_day(15)

    def test_rejects_invalid_day(self):
        c = _make(closing_day=None)
        with pytest.raises(InvalidCreditCardError, match="closing_day"):
            c.set_closing_day(0)
        with pytest.raises(InvalidCreditCardError, match="closing_day"):
            c.set_closing_day(32)
