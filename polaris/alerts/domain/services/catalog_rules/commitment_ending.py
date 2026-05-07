from __future__ import annotations

from datetime import date

from dateutil.relativedelta import relativedelta
from sqlalchemy import asc, select
from sqlalchemy.orm import Session

from polaris.alerts.domain.alert_config import AlertConfig
from polaris.alerts.domain.services.rules import AlertRule, register
from polaris.alerts.domain.services.triggers import AlertTrigger
from polaris.infra.db.models.long_term_commitment import LongTermCommitmentModel


class CommitmentEndingRule(AlertRule):
    alert_id = "commitment_ending"

    def evaluate(self, session: Session, *, config: AlertConfig, today: date) -> list[AlertTrigger]:
        thresholds = config.thresholds or {"months_ahead": 3}
        months_ahead = int(thresholds.get("months_ahead", 3))
        horizon = today + relativedelta(months=months_ahead)
        rows = session.scalars(
            select(LongTermCommitmentModel)
            .where(
                LongTermCommitmentModel.end_date.is_not(None),
                LongTermCommitmentModel.end_date >= today,
                LongTermCommitmentModel.end_date <= horizon,
            )
            .order_by(asc(LongTermCommitmentModel.id))
        ).all()
        return [
            AlertTrigger(
                alert_id=self.alert_id,
                dedup_key=row.id,
                payload={
                    "commitment_id": row.id,
                    "description": row.description,
                    "end_date": row.end_date.isoformat() if row.end_date else None,
                    "monthly_value": str(row.monthly_value),
                },
            )
            for row in rows
        ]


register(CommitmentEndingRule())
