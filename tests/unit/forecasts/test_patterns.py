"""Unit tests for detect_patterns — 3 PRD §5.3 patterns."""

from decimal import Decimal

from polaris.forecasts.domain.services.patterns import detect_patterns


def test_category_above_average_fires() -> None:
    insights = detect_patterns(
        current_month="2026-04",
        current_spend_by_category={"food": Decimal("1500")},
        prev3_spend_by_category={"food": [Decimal("1100"), Decimal("1100"), Decimal("1100")]},
        current_spend_after_day20=Decimal("0"),
        current_total_outflows=Decimal("1500"),
    )
    types = [i.type for i in insights]
    assert "category_above_average" in types
    cat = next(i for i in insights if i.type == "category_above_average")
    assert cat.category == "food"
    # 1500/1100 = 1.3636... > 1.30
    assert cat.delta_pct is not None and cat.delta_pct > Decimal("30")


def test_category_above_average_no_fire_under_threshold() -> None:
    insights = detect_patterns(
        current_month="2026-04",
        current_spend_by_category={"food": Decimal("1300")},
        prev3_spend_by_category={"food": [Decimal("1100"), Decimal("1100"), Decimal("1100")]},
        current_spend_after_day20=Decimal("0"),
        current_total_outflows=Decimal("1300"),
    )
    # 1300/1100 = 1.18 < 1.30 → no fire
    assert not any(i.type == "category_above_average" for i in insights)


def test_end_of_month_concentration_fires() -> None:
    insights = detect_patterns(
        current_month="2026-04",
        current_spend_by_category={"food": Decimal("1000")},
        prev3_spend_by_category={"food": [Decimal("1000"), Decimal("1000"), Decimal("1000")]},
        current_spend_after_day20=Decimal("700"),
        current_total_outflows=Decimal("1000"),
    )
    # 700/1000 = 0.7 > 0.6 → fires
    assert any(i.type == "end_of_month_concentration" for i in insights)


def test_end_of_month_concentration_no_fire() -> None:
    insights = detect_patterns(
        current_month="2026-04",
        current_spend_by_category={"food": Decimal("1000")},
        prev3_spend_by_category={"food": [Decimal("1000"), Decimal("1000"), Decimal("1000")]},
        current_spend_after_day20=Decimal("400"),
        current_total_outflows=Decimal("1000"),
    )
    assert not any(i.type == "end_of_month_concentration" for i in insights)


def test_sustained_increase_fires() -> None:
    insights = detect_patterns(
        current_month="2026-04",
        current_spend_by_category={"food": Decimal("700")},
        prev3_spend_by_category={"food": [Decimal("500"), Decimal("600"), Decimal("650")]},
        current_spend_after_day20=Decimal("0"),
        current_total_outflows=Decimal("700"),
    )
    sustained = [i for i in insights if i.type == "sustained_increase"]
    # Last 3 of [500, 600, 650, 700] = [600, 650, 700] strictly increasing
    assert any(i.category == "food" for i in sustained)


def test_sustained_increase_no_fire_when_drops() -> None:
    insights = detect_patterns(
        current_month="2026-04",
        current_spend_by_category={"food": Decimal("580")},
        prev3_spend_by_category={"food": [Decimal("400"), Decimal("500"), Decimal("600")]},
        current_spend_after_day20=Decimal("0"),
        current_total_outflows=Decimal("580"),
    )
    # Last 3 of [400, 500, 600, 580] = [500, 600, 580] not strictly increasing
    assert not any(i.type == "sustained_increase" for i in insights)


def test_no_signals_returns_empty() -> None:
    insights = detect_patterns(
        current_month="2026-04",
        current_spend_by_category={},
        prev3_spend_by_category={},
        current_spend_after_day20=Decimal("0"),
        current_total_outflows=Decimal("0"),
    )
    assert insights == []
