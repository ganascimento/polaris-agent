"""Unit tests for compare_months (pure function)."""

from decimal import Decimal

from polaris.forecasts.domain.services.compare import (
    CompareReport,
    MonthSummary,
    compare_months,
)


def test_compare_three_months() -> None:
    summaries = [
        MonthSummary(
            reference_month="2026-04",
            total_outflows=Decimal("1500"),
            by_category={"food": Decimal("800"), "transport": Decimal("700")},
        ),
        MonthSummary(
            reference_month="2026-03",
            total_outflows=Decimal("1000"),
            by_category={"food": Decimal("600"), "transport": Decimal("400")},
        ),
        MonthSummary(
            reference_month="2026-02",
            total_outflows=Decimal("1200"),
            by_category={"food": Decimal("700"), "transport": Decimal("500")},
        ),
    ]
    out = compare_months(summaries=summaries)
    assert isinstance(out, CompareReport)
    assert "2026-04" in out.months
    assert out.deltas["2026-04_vs_2026-03"].total_delta == Decimal("500")
    # 50% increase
    assert out.deltas["2026-04_vs_2026-03"].total_delta_pct == Decimal("50.00")
    assert out.deltas["2026-03_vs_2026-02"].total_delta == Decimal("-200")


def test_compare_two_months() -> None:
    summaries = [
        MonthSummary("2026-04", Decimal("1000"), {}),
        MonthSummary("2026-03", Decimal("800"), {}),
    ]
    out = compare_months(summaries=summaries)
    assert "2026-04_vs_2026-03" in out.deltas
    assert out.deltas["2026-04_vs_2026-03"].total_delta == Decimal("200")
    assert out.deltas["2026-04_vs_2026-03"].total_delta_pct == Decimal("25.00")


def test_compare_handles_zero_division() -> None:
    summaries = [
        MonthSummary("2026-04", Decimal("500"), {}),
        MonthSummary("2026-03", Decimal("0"), {}),
    ]
    out = compare_months(summaries=summaries)
    # When prev is 0, pct is treated as 0
    assert out.deltas["2026-04_vs_2026-03"].total_delta_pct == Decimal("0")
