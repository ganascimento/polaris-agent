from __future__ import annotations

from datetime import UTC, date, datetime, time
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from polaris.alerts.domain.alert_config import AlertConfig
from polaris.alerts.domain.services._date_utils import (
    previous_reference_months,
    reference_month_of,
    start_of_month_of,
)
from polaris.alerts.domain.services.rules import AlertRule, register
from polaris.alerts.domain.services.triggers import AlertTrigger
from polaris.expenses.repository import BankTransactionRepository
from polaris.infra.db.models.bank_transaction import BankTransactionModel


class CategoryOverAverageRule(AlertRule):
    alert_id = "category_over_average"

    def evaluate(self, session: Session, *, config: AlertConfig, today: date) -> list[AlertTrigger]:
        thresholds = config.thresholds or {"pct_of_avg_3m": 100}
        pct = int(thresholds.get("pct_of_avg_3m", 100))
        ratio = Decimal(pct) / Decimal(100)
        ref = reference_month_of(today)
        prev_3 = previous_reference_months(ref, 3)

        history = BankTransactionRepository(session).aggregate_outflows_by_month_and_category(
            prev_3
        )

        avg_by_cat: dict[str, Decimal] = {}
        for ref_month in prev_3:
            for cat, total in history.get(ref_month, {}).items():
                avg_by_cat.setdefault(cat, Decimal("0"))
                avg_by_cat[cat] += total

        eligible: dict[str, Decimal] = {}
        for cat in avg_by_cat:
            present = sum(1 for ref_month in prev_3 if cat in history.get(ref_month, {}))
            if present >= 3:
                eligible[cat] = avg_by_cat[cat] / Decimal(3)

        start_dt = datetime.combine(start_of_month_of(today), time.min, tzinfo=UTC)
        end_dt = datetime.combine(today, time.max, tzinfo=UTC)
        rows = session.execute(
            select(
                BankTransactionModel.category,
                func.sum(func.abs(BankTransactionModel.value)),
            )
            .where(
                BankTransactionModel.occurred_at >= start_dt,
                BankTransactionModel.occurred_at <= end_dt,
                BankTransactionModel.value < 0,
            )
            .group_by(BankTransactionModel.category)
        ).all()
        mtd: dict[str, Decimal] = {cat: Decimal(total) for cat, total in rows if total is not None}

        triggers: list[AlertTrigger] = []
        for cat in sorted(eligible):
            avg = eligible[cat]
            if avg <= 0:
                continue
            current = mtd.get(cat, Decimal("0"))
            if current <= avg * ratio:
                continue
            pct_of_avg = (current / avg * Decimal(100)).quantize(Decimal("0.01"))
            triggers.append(
                AlertTrigger(
                    alert_id=self.alert_id,
                    dedup_key=f"{ref}:{cat}",
                    payload={
                        "category": cat,
                        "reference_month": ref,
                        "current": str(current),
                        "avg_3m": str(avg),
                        "pct_of_avg": str(pct_of_avg),
                    },
                )
            )
        return triggers


register(CategoryOverAverageRule())
