from __future__ import annotations

from datetime import date

from sqlalchemy import asc, select
from sqlalchemy.orm import Session

from polaris.alerts.domain.alert_config import AlertConfig
from polaris.alerts.domain.services.rules import AlertRule, register
from polaris.alerts.domain.services.triggers import AlertTrigger
from polaris.infra.db.models.fixed_expense_entry import FixedExpenseEntryModel


class OverdueUnpaidRule(AlertRule):
    alert_id = "overdue_unpaid"

    def evaluate(self, session: Session, *, config: AlertConfig, today: date) -> list[AlertTrigger]:
        rows = session.scalars(
            select(FixedExpenseEntryModel)
            .where(
                FixedExpenseEntryModel.due_date < today,
                FixedExpenseEntryModel.paid.is_(False),
            )
            .order_by(asc(FixedExpenseEntryModel.due_date), asc(FixedExpenseEntryModel.id))
        ).all()
        return [
            AlertTrigger(
                alert_id=self.alert_id,
                dedup_key=row.id,
                payload={
                    "entry_id": row.id,
                    "description": row.description,
                    "due_date": row.due_date.isoformat(),
                    "value": str(row.value),
                    "days_overdue": (today - row.due_date).days,
                },
            )
            for row in rows
        ]


register(OverdueUnpaidRule())
