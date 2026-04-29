from datetime import date

import pytest

from polaris.expenses._dates import due_date_for_month, parse_year_month

# ── parse_year_month ─────────────────────────────────────────────────────


def test_parse_year_month_valid():
    assert parse_year_month("2026-04") == (2026, 4)
    assert parse_year_month("2026-12") == (2026, 12)


def test_parse_year_month_invalid_format():
    with pytest.raises(ValueError, match="YYYY-MM"):
        parse_year_month("invalid")
    with pytest.raises(ValueError, match="YYYY-MM"):
        parse_year_month("2026-4")
    with pytest.raises(ValueError, match="YYYY-MM"):
        parse_year_month("04-2026")


def test_parse_year_month_invalid_month():
    with pytest.raises(ValueError, match="month must be"):
        parse_year_month("2026-13")
    with pytest.raises(ValueError, match="month must be"):
        parse_year_month("2026-00")


# ── due_date_for_month ───────────────────────────────────────────────────


def test_due_date_april_15():
    assert due_date_for_month("2026-04", 15) == date(2026, 4, 15)


def test_due_date_february_31_clamps_to_last_day_non_leap():
    assert due_date_for_month("2026-02", 31) == date(2026, 2, 28)


def test_due_date_february_31_clamps_to_29_leap_year():
    assert due_date_for_month("2024-02", 31) == date(2024, 2, 29)


def test_due_date_invalid_due_day_raises():
    with pytest.raises(ValueError, match="due_day"):
        due_date_for_month("2026-04", 0)
    with pytest.raises(ValueError, match="due_day"):
        due_date_for_month("2026-04", 32)


def test_due_date_invalid_reference_month_raises():
    with pytest.raises(ValueError, match="YYYY-MM"):
        due_date_for_month("invalid", 10)


def test_due_date_purity_no_imports():
    """Smoke: module must not import sqlalchemy/langchain/pydantic."""
    import polaris.expenses._dates as mod

    with open(mod.__file__) as f:
        src = f.read()
    for forbidden in ("sqlalchemy", "langchain", "pydantic"):
        assert forbidden.lower() not in src.lower()
