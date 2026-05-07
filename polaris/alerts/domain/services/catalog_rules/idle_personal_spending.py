from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from polaris.alerts.domain.alert_config import AlertConfig
from polaris.alerts.domain.services.rules import AlertRule, register
from polaris.alerts.domain.services.triggers import AlertTrigger
from polaris.infra.db.enums import TransactionCategory
from polaris.infra.db.models.bank_transaction import BankTransactionModel

_LEISURE_CATEGORIES = (TransactionCategory.leisure_and_personal.value,)


class IdlePersonalSpendingRule(AlertRule):
    alert_id = "idle_personal_spending"

    def evaluate(self, session: Session, *, config: AlertConfig, today: date) -> list[AlertTrigger]:
        thresholds = config.thresholds or {"weeks": 3}
        weeks = int(thresholds.get("weeks", 3))
        since = today - timedelta(weeks=weeks)
        start_dt = datetime.combine(since, time.min, tzinfo=UTC)
        end_dt = datetime.combine(today, time.max, tzinfo=UTC)

        total = session.scalar(
            select(func.coalesce(func.sum(func.abs(BankTransactionModel.value)), 0)).where(
                BankTransactionModel.occurred_at >= start_dt,
                BankTransactionModel.occurred_at <= end_dt,
                BankTransactionModel.value < 0,
                BankTransactionModel.category.in_(_LEISURE_CATEGORIES),
            )
        )
        spend = Decimal(total) if total is not None else Decimal("0")
        if spend > 0:
            return []
        return [
            AlertTrigger(
                alert_id=self.alert_id,
                dedup_key=today.isoformat(),
                payload={"weeks": weeks, "since": since.isoformat()},
            )
        ]


register(IdlePersonalSpendingRule())
