from __future__ import annotations

from datetime import date
from decimal import Decimal

from sqlalchemy import asc, select
from sqlalchemy.orm import Session

from polaris.alerts.domain.alert_config import AlertConfig
from polaris.alerts.domain.services._date_utils import (
    previous_reference_months,
    reference_month_of,
)
from polaris.alerts.domain.services.rules import AlertRule, register
from polaris.alerts.domain.services.triggers import AlertTrigger
from polaris.infra.db.enums import InvoiceStatus
from polaris.infra.db.models.credit_card import CreditCardModel
from polaris.infra.db.models.credit_card_invoice import CreditCardInvoiceModel


class InvoiceAboveAverageRule(AlertRule):
    alert_id = "invoice_above_average"

    def evaluate(self, session: Session, *, config: AlertConfig, today: date) -> list[AlertTrigger]:
        thresholds = config.thresholds or {"pct_above_avg_3m": 20}
        pct = int(thresholds.get("pct_above_avg_3m", 20))
        factor = Decimal(1) + Decimal(pct) / Decimal(100)
        ref = reference_month_of(today)
        prev_3 = previous_reference_months(ref, 3)

        cards = session.scalars(select(CreditCardModel).order_by(asc(CreditCardModel.id))).all()
        triggers: list[AlertTrigger] = []
        for card in cards:
            history = session.scalars(
                select(CreditCardInvoiceModel).where(
                    CreditCardInvoiceModel.card_id == card.id,
                    CreditCardInvoiceModel.reference_month.in_(prev_3),
                    CreditCardInvoiceModel.status == InvoiceStatus.closed,
                )
            ).all()
            if len(history) < 3:
                continue
            avg = sum((inv.total_value for inv in history), Decimal("0")) / Decimal(3)
            if avg <= 0:
                continue

            current = session.scalar(
                select(CreditCardInvoiceModel).where(
                    CreditCardInvoiceModel.card_id == card.id,
                    CreditCardInvoiceModel.reference_month == ref,
                )
            )
            if current is None:
                continue
            if current.total_value <= avg * factor:
                continue

            pct_diff = ((current.total_value - avg) / avg * Decimal(100)).quantize(Decimal("0.01"))
            triggers.append(
                AlertTrigger(
                    alert_id=self.alert_id,
                    dedup_key=f"{ref}:{card.id}",
                    payload={
                        "card_id": card.id,
                        "card_nickname": card.nickname,
                        "reference_month": ref,
                        "current_total": str(current.total_value),
                        "avg_3m": str(avg),
                        "pct_diff": str(pct_diff),
                    },
                )
            )
        return triggers


register(InvoiceAboveAverageRule())
