from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from polaris.expenses.domain.exceptions import InvalidFixedExpenseEntryError
from polaris.expenses.domain.fixed_expense_entry import FixedExpenseEntry


def _make(**overrides) -> FixedExpenseEntry:
    defaults = dict(
        id=None,
        template_id=None,
        reference_month="2026-04",
        description="Aluguel",
        category="housing",
        due_date=date(2026, 4, 10),
        value=Decimal("2500"),
        paid=False,
        paid_at=None,
    )
    defaults.update(overrides)
    return FixedExpenseEntry(**defaults)


class TestPostInit:
    def test_strips_description(self):
        e = _make(description="  Aluguel  ")
        assert e.description == "Aluguel"

    def test_rejects_empty_description(self):
        with pytest.raises(InvalidFixedExpenseEntryError, match="description"):
            _make(description="   ")

    def test_rejects_zero_value(self):
        with pytest.raises(InvalidFixedExpenseEntryError, match="value"):
            _make(value=Decimal("0"))

    def test_rejects_negative_value(self):
        with pytest.raises(InvalidFixedExpenseEntryError, match="value"):
            _make(value=Decimal("-1"))

    def test_rejects_invalid_reference_month(self):
        with pytest.raises(InvalidFixedExpenseEntryError, match="reference_month"):
            _make(reference_month="04-2026")
        with pytest.raises(InvalidFixedExpenseEntryError, match="reference_month"):
            _make(reference_month="20260")


class TestMarkPaid:
    def test_first_call_marks_paid(self):
        e = _make()
        now = datetime.now(UTC)
        assert e.mark_paid(now) is True
        assert e.paid is True
        assert e.paid_at == now

    def test_idempotent_second_call(self):
        e = _make(paid=True, paid_at=datetime(2026, 4, 1, tzinfo=UTC))
        assert e.mark_paid(datetime.now(UTC)) is False
        # paid_at unchanged
        assert e.paid_at == datetime(2026, 4, 1, tzinfo=UTC)


class TestUnmark:
    def test_unmark_resets_state(self):
        e = _make(paid=True, paid_at=datetime.now(UTC))
        e.unmark()
        assert e.paid is False
        assert e.paid_at is None

    def test_unmark_raises_when_not_paid(self):
        e = _make()
        with pytest.raises(InvalidFixedExpenseEntryError, match="not marked"):
            e.unmark()
