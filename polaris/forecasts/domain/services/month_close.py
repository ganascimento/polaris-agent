from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any


@dataclass(frozen=True)
class MonthCloseForecast:
    current_balance: Decimal
    outflows_remaining: Decimal
    expected_card_payments: Decimal
    projected_balance_eom: Decimal
    open_fixed_expenses_count: int
    reference_date: date
    reference_month: str


def build_month_close_forecast(
    *,
    reference_date: date,
    reference_month: str,
    bank_transaction_balance_until: Decimal,
    open_entries_due_in_remaining_month: list[Any],
    draft_invoice_payments_in_remaining_month: list[Any],
) -> MonthCloseForecast:
    outflows_remaining = sum((e.value for e in open_entries_due_in_remaining_month), Decimal("0"))
    expected_card_payments = sum(
        (i.total_value for i in draft_invoice_payments_in_remaining_month),
        Decimal("0"),
    )
    projected = bank_transaction_balance_until - outflows_remaining - expected_card_payments
    return MonthCloseForecast(
        current_balance=bank_transaction_balance_until,
        outflows_remaining=outflows_remaining,
        expected_card_payments=expected_card_payments,
        projected_balance_eom=projected,
        open_fixed_expenses_count=len(open_entries_due_in_remaining_month),
        reference_date=reference_date,
        reference_month=reference_month,
    )
