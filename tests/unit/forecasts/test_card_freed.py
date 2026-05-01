"""Unit tests for build_card_freed_forecast (pure function)."""

from dataclasses import dataclass
from decimal import Decimal

from polaris.forecasts.domain.services.card_freed import (
    CardFreedForecast,
    build_card_freed_forecast,
)


@dataclass
class _Purchase:
    monthly_value: Decimal
    last_installment_month: str


def test_aggregates_by_month_following_last() -> None:
    purchases = [
        _Purchase(Decimal("500"), "2026-04"),  # frees in 2026-05
        _Purchase(Decimal("300"), "2026-06"),  # frees in 2026-07
    ]
    out = build_card_freed_forecast(
        active_purchases=purchases, current_month="2026-04", horizon_months=6
    )
    assert isinstance(out, CardFreedForecast)
    assert out.by_month["2026-05"] == Decimal("500")
    assert out.by_month["2026-07"] == Decimal("300")
    assert out.total_freed == Decimal("800")
    assert out.horizon_months == 6


def test_zero_when_no_purchases() -> None:
    out = build_card_freed_forecast(active_purchases=[], current_month="2026-04", horizon_months=3)
    assert out.total_freed == Decimal("0")
    assert all(v == Decimal("0") for v in out.by_month.values())


def test_purchases_beyond_horizon_skipped() -> None:
    purchases = [
        _Purchase(Decimal("500"), "2027-04"),  # frees in 2027-05; outside 6-month horizon
    ]
    out = build_card_freed_forecast(
        active_purchases=purchases, current_month="2026-04", horizon_months=6
    )
    assert out.total_freed == Decimal("0")


def test_multiple_purchases_same_freed_month() -> None:
    purchases = [
        _Purchase(Decimal("200"), "2026-04"),
        _Purchase(Decimal("300"), "2026-04"),
    ]
    out = build_card_freed_forecast(
        active_purchases=purchases, current_month="2026-04", horizon_months=3
    )
    assert out.by_month["2026-05"] == Decimal("500")
    assert out.total_freed == Decimal("500")
