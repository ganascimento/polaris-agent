from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from polaris.forecasts._helpers import iter_months, next_month


@dataclass(frozen=True)
class CardFreedForecast:
    by_month: dict[str, Decimal]
    total_freed: Decimal
    horizon_months: int


def build_card_freed_forecast(
    *,
    active_purchases: list[Any],
    current_month: str,
    horizon_months: int,
) -> CardFreedForecast:
    horizon_list = list(iter_months(next_month(current_month), horizon_months, direction="forward"))
    by_month: dict[str, Decimal] = {m: Decimal("0") for m in horizon_list}

    for p in active_purchases:
        freed_at = next_month(p.last_installment_month)
        if freed_at in by_month:
            by_month[freed_at] += p.monthly_value

    total = sum(by_month.values(), Decimal("0"))
    return CardFreedForecast(by_month=by_month, total_freed=total, horizon_months=horizon_months)
