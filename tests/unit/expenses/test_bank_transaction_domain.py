from datetime import UTC, datetime
from decimal import Decimal

import pytest

from polaris.expenses.domain.bank_transaction import BankTransaction
from polaris.expenses.domain.exceptions import (
    InvalidBankTransactionError,
    TransactionAlreadyAssignedError,
)


def _make(**overrides) -> BankTransaction:
    defaults = dict(
        id=None,
        occurred_at=datetime(2026, 4, 28, 10, 0, tzinfo=UTC),
        value=Decimal("-100"),
        description="Cinema",
        raw_description="ALAMEDA CINEMA",
        category="other",
        external_id=None,
        entry_id=None,
        ingestion_id="ingest-1",
    )
    defaults.update(overrides)
    return BankTransaction(**defaults)


class TestPostInit:
    def test_rejects_zero_value(self):
        with pytest.raises(InvalidBankTransactionError, match="value"):
            _make(value=Decimal("0"))

    def test_rejects_empty_description(self):
        with pytest.raises(InvalidBankTransactionError, match="description"):
            _make(description="   ")

    def test_strips_description(self):
        t = _make(description="  Cinema  ")
        assert t.description == "Cinema"

    def test_normalises_empty_external_id_to_none(self):
        t = _make(external_id="  ")
        assert t.external_id is None

    def test_keeps_real_external_id(self):
        t = _make(external_id="ABC123")
        assert t.external_id == "ABC123"


class TestIsOutflow:
    def test_negative_value_is_outflow(self):
        assert _make(value=Decimal("-100")).is_outflow() is True

    def test_positive_value_is_not_outflow(self):
        assert _make(value=Decimal("250")).is_outflow() is False


class TestAssignToEntry:
    def test_assigns_when_unset(self):
        t = _make()
        t.assign_to_entry("entry-1")
        assert t.entry_id == "entry-1"

    def test_idempotent_same_id(self):
        t = _make(entry_id="entry-1")
        t.assign_to_entry("entry-1")
        assert t.entry_id == "entry-1"

    def test_raises_on_change(self):
        t = _make(entry_id="entry-1")
        with pytest.raises(TransactionAlreadyAssignedError):
            t.assign_to_entry("entry-2")


class TestUpdateStatus:
    def test_returns_true_on_value_change(self):
        t = _make(value=Decimal("-100"))
        assert t.update_status(value=Decimal("-150")) is True
        assert t.value == Decimal("-150")

    def test_returns_true_on_description_change(self):
        t = _make(description="Cinema")
        assert t.update_status(description="Cinema HD") is True
        assert t.description == "Cinema HD"

    def test_returns_false_when_nothing_changed(self):
        t = _make(value=Decimal("-100"), description="Cinema")
        assert t.update_status(value=Decimal("-100"), description="Cinema") is False

    def test_rejects_zero_value(self):
        t = _make()
        with pytest.raises(InvalidBankTransactionError):
            t.update_status(value=Decimal("0"))

    def test_rejects_empty_description(self):
        t = _make()
        with pytest.raises(InvalidBankTransactionError):
            t.update_status(description="   ")
