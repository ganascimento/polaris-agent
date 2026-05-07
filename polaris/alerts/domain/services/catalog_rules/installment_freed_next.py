from __future__ import annotations

from datetime import date

from sqlalchemy import asc, select
from sqlalchemy.orm import Session

from polaris.alerts.domain.alert_config import AlertConfig
from polaris.alerts.domain.services._date_utils import (
    next_reference_month,
    reference_month_of,
)
from polaris.alerts.domain.services.rules import AlertRule, register
from polaris.alerts.domain.services.triggers import AlertTrigger
from polaris.infra.db.models.credit_card import CreditCardModel
from polaris.infra.db.models.credit_card_purchase import CreditCardPurchaseModel


class InstallmentFreedNextRule(AlertRule):
    alert_id = "installment_freed_next"

    def evaluate(self, session: Session, *, config: AlertConfig, today: date) -> list[AlertTrigger]:
        ref = reference_month_of(today)
        rows = session.scalars(
            select(CreditCardPurchaseModel)
            .where(
                CreditCardPurchaseModel.last_installment_month == ref,
                CreditCardPurchaseModel.installments_total > 1,
            )
            .order_by(asc(CreditCardPurchaseModel.id))
        ).all()
        triggers: list[AlertTrigger] = []
        for row in rows:
            card = session.get(CreditCardModel, row.card_id)
            triggers.append(
                AlertTrigger(
                    alert_id=self.alert_id,
                    dedup_key=row.id,
                    payload={
                        "purchase_id": row.id,
                        "description": row.description,
                        "monthly_value": str(row.monthly_value),
                        "freed_from_month": next_reference_month(ref),
                        "card_nickname": card.nickname if card else None,
                    },
                )
            )
        return triggers


register(InstallmentFreedNextRule())
