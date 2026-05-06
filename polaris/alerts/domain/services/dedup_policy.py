from __future__ import annotations

from collections.abc import Mapping
from datetime import timedelta

DEDUP_TTL: Mapping[str, timedelta | None] = {
    "bills_due_today": timedelta(days=1),
    "low_balance": timedelta(days=30),
    "overdue_unpaid": timedelta(days=7),
    "invoice_above_average": timedelta(days=30),
    "category_over_average": timedelta(days=30),
    "idle_personal_spending": timedelta(days=7),
    "new_subscription": None,
    "subscription_overlimit": timedelta(days=30),
    "installment_freed_next": None,
    "surplus_streak": timedelta(days=30),
    "commitment_ending": None,
    "invoice_closed": None,
}

DEFAULT_DEDUP_TTL = timedelta(days=1)
