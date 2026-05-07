from __future__ import annotations

from datetime import UTC, date, datetime, time

from sqlalchemy import asc, select
from sqlalchemy.orm import Session

from polaris.alerts.domain.alert_config import AlertConfig
from polaris.alerts.domain.services._date_utils import start_of_month_of
from polaris.alerts.domain.services.rules import AlertRule, register
from polaris.alerts.domain.services.triggers import AlertTrigger
from polaris.infra.db.models.credit_card_purchase import CreditCardPurchaseModel
from polaris.infra.db.models.fixed_expense_template import FixedExpenseTemplateModel


class NewSubscriptionRule(AlertRule):
    alert_id = "new_subscription"

    def evaluate(self, session: Session, *, config: AlertConfig, today: date) -> list[AlertTrigger]:
        start = start_of_month_of(today)
        start_dt = datetime.combine(start, time.min, tzinfo=UTC)

        templates = session.scalars(
            select(FixedExpenseTemplateModel)
            .where(
                FixedExpenseTemplateModel.subscription_subcategory.is_not(None),
                FixedExpenseTemplateModel.created_at >= start_dt,
            )
            .order_by(asc(FixedExpenseTemplateModel.id))
        ).all()
        purchases = session.scalars(
            select(CreditCardPurchaseModel)
            .where(
                CreditCardPurchaseModel.subscription_subcategory.is_not(None),
                CreditCardPurchaseModel.purchase_date >= start,
            )
            .order_by(asc(CreditCardPurchaseModel.id))
        ).all()

        triggers: list[AlertTrigger] = []
        for t in templates:
            triggers.append(
                AlertTrigger(
                    alert_id=self.alert_id,
                    dedup_key=t.id,
                    payload={
                        "source": "template",
                        "id": t.id,
                        "description": t.description,
                        "subcategory": t.subscription_subcategory.value
                        if t.subscription_subcategory is not None
                        else None,
                    },
                )
            )
        for p in purchases:
            triggers.append(
                AlertTrigger(
                    alert_id=self.alert_id,
                    dedup_key=p.id,
                    payload={
                        "source": "purchase",
                        "id": p.id,
                        "description": p.description,
                        "subcategory": p.subscription_subcategory.value
                        if p.subscription_subcategory is not None
                        else None,
                    },
                )
            )
        return triggers


register(NewSubscriptionRule())
