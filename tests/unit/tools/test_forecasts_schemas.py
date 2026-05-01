"""Unit tests for Pydantic schemas in polaris/tools/_schemas/forecasts.py."""

from datetime import date

import pytest
from pydantic import ValidationError

from polaris.tools._schemas.forecasts import (
    CompareMonthsInput,
    ForecastCardFreedInput,
    ForecastMonthCloseInput,
    GetActiveCommitmentsInput,
    GetPatternInsightsInput,
)


def test_forecast_month_close_default() -> None:
    x = ForecastMonthCloseInput()
    assert x.reference_date is None


def test_forecast_month_close_accepts_date() -> None:
    x = ForecastMonthCloseInput(reference_date=date(2026, 4, 15))
    assert x.reference_date == date(2026, 4, 15)


def test_forecast_card_freed_default() -> None:
    x = ForecastCardFreedInput()
    assert x.horizon_months == 6


def test_forecast_card_freed_bounds() -> None:
    ForecastCardFreedInput(horizon_months=1)
    ForecastCardFreedInput(horizon_months=24)
    with pytest.raises(ValidationError):
        ForecastCardFreedInput(horizon_months=0)
    with pytest.raises(ValidationError):
        ForecastCardFreedInput(horizon_months=25)


def test_get_active_commitments_empty() -> None:
    GetActiveCommitmentsInput()


def test_compare_months_min_max() -> None:
    CompareMonthsInput(reference_months=["2026-04", "2026-03"])
    CompareMonthsInput(reference_months=[f"2026-{i:02d}" for i in range(1, 13)])
    with pytest.raises(ValidationError):
        CompareMonthsInput(reference_months=["2026-04"])  # below min 2
    with pytest.raises(ValidationError):
        CompareMonthsInput(reference_months=[f"2026-{i:02d}" for i in range(1, 14)])  # > 12


def test_compare_months_format_validator() -> None:
    with pytest.raises(ValidationError):
        CompareMonthsInput(reference_months=["2026-13", "2026-12"])
    with pytest.raises(ValidationError):
        CompareMonthsInput(reference_months=["2026-04", "bad"])


def test_get_pattern_insights_default() -> None:
    x = GetPatternInsightsInput()
    assert x.reference_month is None


def test_get_pattern_insights_format() -> None:
    GetPatternInsightsInput(reference_month="2026-04")
    with pytest.raises(ValidationError):
        GetPatternInsightsInput(reference_month="2026-13")
