from datetime import date, datetime
from decimal import Decimal

import pytest

from polaris.ingestion.parsers._value_coerce import (
    coerce_date,
    coerce_datetime,
    coerce_decimal,
    coerce_year_month,
)


class TestCoerceDecimal:
    def test_pt_br_format(self):
        assert coerce_decimal("2.500,00") == Decimal("2500.00")

    def test_pt_br_simple_comma(self):
        assert coerce_decimal("1500,50") == Decimal("1500.50")

    def test_en_us_format(self):
        assert coerce_decimal("2,500.00") == Decimal("2500.00")

    def test_currency_prefix_pt_br(self):
        assert coerce_decimal("R$ 250,50") == Decimal("250.50")

    def test_currency_prefix_pt_br_with_thousands(self):
        assert coerce_decimal("R$ 2.500,00") == Decimal("2500.00")

    def test_currency_prefix_en_us(self):
        assert coerce_decimal("$ 250.50") == Decimal("250.50")

    def test_usd_prefix(self):
        assert coerce_decimal("USD 1500") == Decimal("1500")

    def test_already_decimal(self):
        assert coerce_decimal(Decimal("100")) == Decimal("100")

    def test_plain_number(self):
        assert coerce_decimal("250.00") == Decimal("250.00")

    def test_invalid_returns_none(self):
        assert coerce_decimal("abc") is None

    def test_empty_returns_none(self):
        assert coerce_decimal("") is None

    def test_none_returns_none(self):
        assert coerce_decimal(None) is None

    def test_negative_number(self):
        assert coerce_decimal("-100.50") == Decimal("-100.50")


class TestCoerceDate:
    @pytest.mark.parametrize(
        "input,expected",
        [
            ("2026-05-15", date(2026, 5, 15)),
            ("15/05/2026", date(2026, 5, 15)),
            ("15-05-2026", date(2026, 5, 15)),
            ("2026/05/15", date(2026, 5, 15)),
        ],
    )
    def test_formats(self, input, expected):
        assert coerce_date(input) == expected

    def test_iso_datetime(self):
        assert coerce_date("2026-05-15T10:30:00") == date(2026, 5, 15)

    def test_invalid_returns_none(self):
        assert coerce_date("abc") is None

    def test_none_returns_none(self):
        assert coerce_date(None) is None

    def test_already_date(self):
        assert coerce_date(date(2026, 1, 1)) == date(2026, 1, 1)


class TestCoerceYearMonth:
    @pytest.mark.parametrize(
        "input,expected",
        [
            ("2026-05", "2026-05"),
            ("05/2026", "2026-05"),
            ("05-2026", "2026-05"),
            ("2026/05", "2026-05"),
            ("2026-05-15", "2026-05"),
            ("15/05/2026", "2026-05"),
        ],
    )
    def test_formats(self, input, expected):
        assert coerce_year_month(input) == expected

    def test_invalid(self):
        assert coerce_year_month("abc") is None

    def test_none(self):
        assert coerce_year_month(None) is None


class TestCoerceDatetime:
    def test_iso_full(self):
        assert coerce_datetime("2026-04-15T10:30:00") == datetime(2026, 4, 15, 10, 30, 0)

    def test_iso_space(self):
        assert coerce_datetime("2026-04-15 10:30:00") == datetime(2026, 4, 15, 10, 30, 0)

    def test_iso_no_seconds(self):
        assert coerce_datetime("2026-04-15T10:30") == datetime(2026, 4, 15, 10, 30)

    def test_iso_space_no_seconds(self):
        assert coerce_datetime("2026-04-15 10:30") == datetime(2026, 4, 15, 10, 30)

    def test_date_only_uses_zero_time(self):
        assert coerce_datetime("2026-04-15") == datetime(2026, 4, 15, 0, 0, 0)

    def test_dd_mm_yyyy_with_time(self):
        assert coerce_datetime("15/04/2026 10:30") == datetime(2026, 4, 15, 10, 30)

    def test_dd_mm_yyyy_with_full_time(self):
        assert coerce_datetime("15/04/2026 10:30:45") == datetime(2026, 4, 15, 10, 30, 45)

    def test_dd_mm_yyyy_only(self):
        assert coerce_datetime("15/04/2026") == datetime(2026, 4, 15, 0, 0, 0)

    def test_invalid_returns_none(self):
        assert coerce_datetime("invalid") is None

    def test_empty_returns_none(self):
        assert coerce_datetime("") is None

    def test_none_returns_none(self):
        assert coerce_datetime(None) is None

    def test_already_datetime(self):
        dt = datetime(2026, 1, 1, 12, 0)
        assert coerce_datetime(dt) == dt

    def test_default_time_zero_false_skips_date_fallback(self):
        assert coerce_datetime("2026-04-15", default_time_zero=False) is None
