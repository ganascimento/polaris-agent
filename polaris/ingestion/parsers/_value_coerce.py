"""Shared coercion helpers consumed by tabular and PDF parsers.

Centralizes:
- `coerce_decimal` — currency-aware Decimal parsing (pt-BR + en-US, prefix-tolerant).
- `coerce_date` — accepts `dd/mm/yyyy`, `yyyy-mm-dd`, and ISO datetime strings.
- `coerce_datetime` — accepts ISO + space + `dd/mm/yyyy` time variants, with date-only
  fallback to `00:00:00` (PRD §5.1.4).
- `coerce_year_month` — produces `YYYY-MM` from common shapes.

All helpers return `None` on failure rather than raising; callers re-validate
business rules locally.
"""

from __future__ import annotations

from datetime import date, datetime, time
from decimal import Decimal, InvalidOperation
from typing import Any

# Order matters: longer tokens first (so "USD" doesn't leave a stray "S" via
# partial replace ordering).
_CURRENCY_TOKENS = ("R$", "r$", "USD", "usd", "$")


def coerce_decimal(raw: Any) -> Decimal | None:
    """Coerce a raw value into a Decimal, or None on failure.

    Handles pt-BR (`R$ 2.500,00`) and en-US (`2,500.00`). Does not enforce
    positivity — callers check that locally.
    """
    if isinstance(raw, Decimal):
        return raw
    if raw is None:
        return None
    s = str(raw).strip()
    for tok in _CURRENCY_TOKENS:
        s = s.replace(tok, "")
    s = s.strip()
    if not s:
        return None
    # pt-BR: 2.500,00 (or 1500,50) → comma is decimal separator
    if s.count(",") == 1 and (s.count(".") == 0 or s.rfind(",") > s.rfind(".")):
        s = s.replace(".", "").replace(",", ".")
    # en-US: 2,500.00 → dot is decimal separator, comma is thousands
    elif s.count(",") >= 1 and s.count(".") == 1 and s.rfind(".") > s.rfind(","):
        s = s.replace(",", "")
    try:
        return Decimal(s)
    except (InvalidOperation, ValueError):
        return None


_DATE_FORMATS = ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%Y/%m/%d")


def coerce_date(raw: Any) -> date | None:
    """Coerce a raw value to a `date`, or None on failure."""
    if isinstance(raw, datetime):
        return raw.date()
    if isinstance(raw, date):
        return raw
    if raw is None:
        return None
    s = str(raw).strip()
    if not s:
        return None
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(s).date()
    except ValueError:
        return None


_DATETIME_FORMATS = (
    "%Y-%m-%dT%H:%M:%S",
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%dT%H:%M",
    "%Y-%m-%d %H:%M",
    "%d/%m/%Y %H:%M:%S",
    "%d/%m/%Y %H:%M",
)


def coerce_datetime(raw: Any, *, default_time_zero: bool = True) -> datetime | None:
    """Coerce a raw value to a `datetime`, or None on failure.

    Tries ISO-with-T, ISO-with-space, and `dd/mm/yyyy hh:mm[:ss]` shapes. When all
    fail and `default_time_zero` is True, falls back to `coerce_date(s)` and pairs
    it with `00:00:00` (PRD §5.1.4: bank statements that publish only a date use
    `00:00` as the convention).
    """
    if isinstance(raw, datetime):
        return raw
    if raw is None:
        return None
    s = str(raw).strip()
    if not s:
        return None
    for fmt in _DATETIME_FORMATS:
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            continue
    if default_time_zero:
        d = coerce_date(s)
        if d is not None:
            return datetime.combine(d, time(0, 0, 0))
    return None


_YEAR_MONTH_FORMATS = ("%Y-%m", "%m/%Y", "%m-%Y", "%Y/%m")


def coerce_year_month(raw: Any) -> str | None:
    """Coerce a raw value to `YYYY-MM`, or None on failure."""
    if raw is None:
        return None
    s = str(raw).strip()
    if not s:
        return None
    for fmt in _YEAR_MONTH_FORMATS:
        try:
            return datetime.strptime(s, fmt).strftime("%Y-%m")
        except ValueError:
            continue
    d = coerce_date(s)
    if d is not None:
        return d.strftime("%Y-%m")
    return None
