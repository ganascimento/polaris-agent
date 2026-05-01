"""Side-effect imports populate `_RULES` via @register at import time."""

from polaris.alerts.domain.services.catalog_rules import (
    bills_due_today,  # noqa: F401
    category_over_average,  # noqa: F401
    commitment_ending,  # noqa: F401
    idle_personal_spending,  # noqa: F401
    installment_freed_next,  # noqa: F401
    invoice_above_average,  # noqa: F401
    invoice_closed,  # noqa: F401
    low_balance,  # noqa: F401
    new_subscription,  # noqa: F401
    overdue_unpaid,  # noqa: F401
    subscription_overlimit,  # noqa: F401
    surplus_streak,  # noqa: F401
)

__all__: list[str] = []
