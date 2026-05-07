from __future__ import annotations

from collections import defaultdict
from datetime import date

from sqlalchemy import asc, select
from sqlalchemy.orm import Session

from polaris.alerts.domain.alert_config import AlertConfig
from polaris.alerts.domain.services._date_utils import reference_month_of
from polaris.alerts.domain.services.rules import AlertRule, register
from polaris.alerts.domain.services.triggers import AlertTrigger
from polaris.infra.db.models.credit_card_purchase import CreditCardPurchaseModel
from polaris.infra.db.models.fixed_expense_template import FixedExpenseTemplateModel


class SubscriptionOverlimitRule(AlertRule):
    alert_id = "subscription_overlimit"

    def evaluate(self, session: Session, *, config: AlertConfig, today: date) -> list[AlertTrigger]:
        if today.day != 1:
            return []
        thresholds = config.thresholds or {"max_per_subcategory": 3}
        limit = int(thresholds.get("max_per_subcategory", 3))
        ref = reference_month_of(today)

        groups: dict[str, list[dict]] = defaultdict(list)
        templates = session.scalars(
            select(FixedExpenseTemplateModel)
            .where(
                FixedExpenseTemplateModel.subscription_subcategory.is_not(None),
                FixedExpenseTemplateModel.active.is_(True),
            )
            .order_by(asc(FixedExpenseTemplateModel.id))
        ).all()
        for t in templates:
            sub = t.subscription_subcategory
            if sub is None:
                continue
            groups[sub.value].append({"id": t.id, "description": t.description})

        purchases = session.scalars(
            select(CreditCardPurchaseModel)
            .where(
                CreditCardPurchaseModel.subscription_subcategory.is_not(None),
                CreditCardPurchaseModel.last_installment_month >= ref,
            )
            .order_by(asc(CreditCardPurchaseModel.id))
        ).all()
        for p in purchases:
            sub = p.subscription_subcategory
            if sub is None:
                continue
            groups[sub.value].append({"id": p.id, "description": p.description})

        triggers: list[AlertTrigger] = []
        for subcategory in sorted(groups):
            items = groups[subcategory]
            if len(items) < limit:
                continue
            triggers.append(
                AlertTrigger(
                    alert_id=self.alert_id,
                    dedup_key=f"{ref}:{subcategory}",
                    payload={
                        "subcategory": subcategory,
                        "count": len(items),
                        "max_per_subcategory": limit,
                        "items": items,
                    },
                )
            )
        return triggers


register(SubscriptionOverlimitRule())
