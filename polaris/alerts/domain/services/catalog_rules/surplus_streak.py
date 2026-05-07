from __future__ import annotations

from datetime import UTC, date, datetime, time
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from polaris.alerts.domain.alert_config import AlertConfig
from polaris.alerts.domain.services._date_utils import (
    previous_reference_months,
    reference_month_of,
)
from polaris.alerts.domain.services.rules import AlertRule, register
from polaris.alerts.domain.services.triggers import AlertTrigger
from polaris.forecasts._helpers import first_day_of_month, last_day_of_month
from polaris.infra.db.models.bank_transaction import BankTransactionModel


class SurplusStreakRule(AlertRule):
    alert_id = "surplus_streak"

    def evaluate(self, session: Session, *, config: AlertConfig, today: date) -> list[AlertTrigger]:
        thresholds = config.thresholds or {"months": 3}
        months = int(thresholds.get("months", 3))
        ref = reference_month_of(today)
        prev = list(reversed(previous_reference_months(ref, months)))

        per_month: list[tuple[str, Decimal]] = []
        for ref_month in prev:
            df = first_day_of_month(ref_month)
            dt = last_day_of_month(ref_month)
            start = datetime.combine(df, time.min, tzinfo=UTC)
            end = datetime.combine(dt, time.max, tzinfo=UTC)
            total = session.scalar(
                select(func.coalesce(func.sum(BankTransactionModel.value), 0)).where(
                    BankTransactionModel.occurred_at >= start,
                    BankTransactionModel.occurred_at <= end,
                )
            )
            per_month.append((ref_month, Decimal(total) if total is not None else Decimal("0")))

        if not per_month or any(v <= 0 for _, v in per_month):
            return []

        avg = sum((v for _, v in per_month), Decimal("0")) / Decimal(len(per_month))
        return [
            AlertTrigger(
                alert_id=self.alert_id,
                dedup_key=ref,
                payload={
                    "months": months,
                    "monthly_surpluses": [
                        {"reference_month": m, "surplus": str(v)} for m, v in per_month
                    ],
                    "average_surplus": str(avg.quantize(Decimal("0.01"))),
                },
            )
        ]


register(SurplusStreakRule())
