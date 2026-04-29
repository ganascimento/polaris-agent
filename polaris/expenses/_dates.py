"""Pure date helpers for the monthly materialisation flow.

`due_date_for_month` clamps `due_day` to the last day of the month — a
template with `due_day=31` becomes `28`/`29` in February depending on
whether it's a leap year. This matches PRD §5.1.2 invariants.
"""

from __future__ import annotations

import calendar
import re
from datetime import date

_REFERENCE_MONTH_RE = re.compile(r"^(\d{4})-(\d{2})$")


def parse_year_month(reference_month: str) -> tuple[int, int]:
    """Validate and split a `YYYY-MM` string into `(year, month)`."""
    if not isinstance(reference_month, str):
        raise ValueError(f"reference_month must be YYYY-MM, got {type(reference_month).__name__}")
    match = _REFERENCE_MONTH_RE.match(reference_month)
    if match is None:
        raise ValueError(f"reference_month must be YYYY-MM, got {reference_month!r}")
    year = int(match.group(1))
    month = int(match.group(2))
    if not 1 <= month <= 12:
        raise ValueError(f"month must be 1..12, got {month}")
    return year, month


def due_date_for_month(reference_month: str, due_day: int) -> date:
    """Return the due date for `reference_month`, clamping `due_day` to the
    last day of the month when the month is shorter."""
    if not 1 <= due_day <= 31:
        raise ValueError(f"due_day must be 1..31, got {due_day}")
    year, month = parse_year_month(reference_month)
    last_day = calendar.monthrange(year, month)[1]
    effective_day = min(due_day, last_day)
    return date(year, month, effective_day)
