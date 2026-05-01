import calendar
from collections.abc import Iterator
from datetime import date
from typing import Literal


def iter_months(
    start: str, count: int, *, direction: Literal["forward", "backward"]
) -> Iterator[str]:
    y, m = (int(x) for x in start.split("-"))
    step = 1 if direction == "forward" else -1
    for _ in range(count):
        yield f"{y:04d}-{m:02d}"
        m += step
        if m == 13:
            m = 1
            y += 1
        elif m == 0:
            m = 12
            y -= 1


def previous_month(reference_month: str) -> str:
    y, m = (int(x) for x in reference_month.split("-"))
    m -= 1
    if m == 0:
        m = 12
        y -= 1
    return f"{y:04d}-{m:02d}"


def next_month(reference_month: str) -> str:
    y, m = (int(x) for x in reference_month.split("-"))
    m += 1
    if m == 13:
        m = 1
        y += 1
    return f"{y:04d}-{m:02d}"


def first_day_of_month(reference_month: str) -> date:
    y, m = (int(x) for x in reference_month.split("-"))
    return date(y, m, 1)


def last_day_of_month(reference_month: str) -> date:
    y, m = (int(x) for x in reference_month.split("-"))
    last = calendar.monthrange(y, m)[1]
    return date(y, m, last)
