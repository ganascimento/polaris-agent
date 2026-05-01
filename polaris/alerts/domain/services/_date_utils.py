from __future__ import annotations

from datetime import date

from dateutil.relativedelta import relativedelta


def reference_month_of(d: date) -> str:
    return f"{d.year:04d}-{d.month:02d}"


def start_of_month_of(d: date) -> date:
    return date(d.year, d.month, 1)


def end_of_month_of(d: date) -> date:
    return start_of_month_of(d) + relativedelta(months=1, days=-1)


def next_reference_month(reference_month: str) -> str:
    y, m = (int(x) for x in reference_month.split("-"))
    m += 1
    if m == 13:
        m = 1
        y += 1
    return f"{y:04d}-{m:02d}"


def previous_reference_months(reference_month: str, count: int) -> list[str]:
    y, m = (int(x) for x in reference_month.split("-"))
    out: list[str] = []
    for _ in range(count):
        m -= 1
        if m == 0:
            m = 12
            y -= 1
        out.append(f"{y:04d}-{m:02d}")
    return out
