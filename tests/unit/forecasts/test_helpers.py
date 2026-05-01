"""Unit tests for polaris/forecasts/_helpers.py."""

from datetime import date

from polaris.forecasts._helpers import (
    first_day_of_month,
    iter_months,
    last_day_of_month,
    previous_month,
)


def test_iter_months_forward() -> None:
    assert list(iter_months("2026-04", 3, direction="forward")) == [
        "2026-04",
        "2026-05",
        "2026-06",
    ]


def test_iter_months_forward_year_boundary() -> None:
    assert list(iter_months("2026-11", 3, direction="forward")) == [
        "2026-11",
        "2026-12",
        "2027-01",
    ]


def test_iter_months_backward() -> None:
    assert list(iter_months("2026-04", 3, direction="backward")) == [
        "2026-04",
        "2026-03",
        "2026-02",
    ]


def test_iter_months_backward_year_boundary() -> None:
    assert list(iter_months("2026-02", 3, direction="backward")) == [
        "2026-02",
        "2026-01",
        "2025-12",
    ]


def test_previous_month() -> None:
    assert previous_month("2026-04") == "2026-03"
    assert previous_month("2026-01") == "2025-12"


def test_first_day_of_month() -> None:
    assert first_day_of_month("2026-04") == date(2026, 4, 1)


def test_last_day_of_month_30() -> None:
    assert last_day_of_month("2026-04") == date(2026, 4, 30)


def test_last_day_of_month_february_non_leap() -> None:
    assert last_day_of_month("2026-02") == date(2026, 2, 28)


def test_last_day_of_month_february_leap() -> None:
    assert last_day_of_month("2024-02") == date(2024, 2, 29)
