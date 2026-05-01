"""Unit tests for build_month_close_forecast (pure function)."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from polaris.forecasts.domain.services.month_close import (
    MonthCloseForecast,
    build_month_close_forecast,
)


@dataclass
class _Entry:
    value: Decimal


@dataclass
class _Invoice:
    total_value: Decimal


def test_simple_projection() -> None:
    out = build_month_close_forecast(
        reference_date=date(2026, 4, 15),
        reference_month="2026-04",
        bank_transaction_balance_until=Decimal("1000"),
        open_entries_due_in_remaining_month=[_Entry(Decimal("300")), _Entry(Decimal("200"))],
        draft_invoice_payments_in_remaining_month=[_Invoice(Decimal("300"))],
    )
    assert isinstance(out, MonthCloseForecast)
    assert out.current_balance == Decimal("1000")
    assert out.outflows_remaining == Decimal("500")
    assert out.expected_card_payments == Decimal("300")
    assert out.projected_balance_eom == Decimal("200")
    assert out.open_fixed_expenses_count == 2
    assert out.reference_date == date(2026, 4, 15)
    assert out.reference_month == "2026-04"


def test_no_outflows_no_card_returns_balance() -> None:
    out = build_month_close_forecast(
        reference_date=date(2026, 4, 15),
        reference_month="2026-04",
        bank_transaction_balance_until=Decimal("500"),
        open_entries_due_in_remaining_month=[],
        draft_invoice_payments_in_remaining_month=[],
    )
    assert out.projected_balance_eom == Decimal("500")
    assert out.open_fixed_expenses_count == 0
    assert out.outflows_remaining == Decimal("0")
    assert out.expected_card_payments == Decimal("0")


def test_negative_projection_when_outflows_exceed_balance() -> None:
    out = build_month_close_forecast(
        reference_date=date(2026, 4, 15),
        reference_month="2026-04",
        bank_transaction_balance_until=Decimal("100"),
        open_entries_due_in_remaining_month=[_Entry(Decimal("500"))],
        draft_invoice_payments_in_remaining_month=[],
    )
    assert out.projected_balance_eom == Decimal("-400")
