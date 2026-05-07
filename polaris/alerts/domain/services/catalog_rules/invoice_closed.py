from __future__ import annotations

from datetime import date

from sqlalchemy import asc, select
from sqlalchemy.orm import Session

from polaris.alerts.domain.alert_config import AlertConfig
from polaris.alerts.domain.services.rules import AlertRule, register
from polaris.alerts.domain.services.triggers import AlertTrigger
from polaris.infra.db.enums import InvoiceStatus
from polaris.infra.db.models.credit_card import CreditCardModel
from polaris.infra.db.models.credit_card_invoice import CreditCardInvoiceModel


class InvoiceClosedRule(AlertRule):
    alert_id = "invoice_closed"

    def evaluate(self, session: Session, *, config: AlertConfig, today: date) -> list[AlertTrigger]:
        rows = session.scalars(
            select(CreditCardInvoiceModel)
            .where(
                CreditCardInvoiceModel.status == InvoiceStatus.closed,
                CreditCardInvoiceModel.closing_date == today,
            )
            .order_by(asc(CreditCardInvoiceModel.id))
        ).all()
        triggers: list[AlertTrigger] = []
        for inv in rows:
            card = session.get(CreditCardModel, inv.card_id)
            triggers.append(
                AlertTrigger(
                    alert_id=self.alert_id,
                    dedup_key=inv.id,
                    payload={
                        "invoice_id": inv.id,
                        "card_id": inv.card_id,
                        "card_nickname": card.nickname if card else None,
                        "reference_month": inv.reference_month,
                        "closing_date": inv.closing_date.isoformat(),
                        "due_date": inv.due_date.isoformat(),
                        "total_value": str(inv.total_value),
                    },
                )
            )
        return triggers


register(InvoiceClosedRule())
