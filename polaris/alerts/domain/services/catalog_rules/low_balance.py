from __future__ import annotations

from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from polaris.alerts.domain.alert_config import AlertConfig
from polaris.alerts.domain.services._date_utils import (
    end_of_month_of,
    reference_month_of,
)
from polaris.alerts.domain.services.rules import AlertRule, register
from polaris.alerts.domain.services.triggers import AlertTrigger
from polaris.expenses.repository import BankTransactionRepository
from polaris.infra.db.enums import InvoiceStatus
from polaris.infra.db.models.credit_card_invoice import CreditCardInvoiceModel
from polaris.infra.db.models.fixed_expense_entry import FixedExpenseEntryModel


class LowBalanceRule(AlertRule):
    alert_id = "low_balance"

    def evaluate(self, session: Session, *, config: AlertConfig, today: date) -> list[AlertTrigger]:
        thresholds = config.thresholds or {"min_balance": 0}
        min_balance = Decimal(str(thresholds.get("min_balance", 0)))
        ref_month = reference_month_of(today)
        end = end_of_month_of(today)

        balance_now = BankTransactionRepository(session).total_balance_until(today)

        unpaid_outflow = Decimal("0")
        rows = session.scalars(
            select(FixedExpenseEntryModel).where(
                FixedExpenseEntryModel.reference_month == ref_month,
                FixedExpenseEntryModel.paid.is_(False),
                FixedExpenseEntryModel.due_date >= today,
                FixedExpenseEntryModel.due_date <= end,
            )
        ).all()
        for r in rows:
            unpaid_outflow += r.value

        invoice_outflow = Decimal("0")
        invs = session.scalars(
            select(CreditCardInvoiceModel).where(
                CreditCardInvoiceModel.status == InvoiceStatus.closed,
                CreditCardInvoiceModel.due_date >= today,
                CreditCardInvoiceModel.due_date <= end,
            )
        ).all()
        for inv in invs:
            invoice_outflow += inv.total_value

        projected = balance_now - unpaid_outflow - invoice_outflow
        if projected >= min_balance:
            return []
        return [
            AlertTrigger(
                alert_id=self.alert_id,
                dedup_key=ref_month,
                payload={
                    "reference_month": ref_month,
                    "projected_balance": str(projected),
                    "min_balance": str(min_balance),
                },
            )
        ]


register(LowBalanceRule())
