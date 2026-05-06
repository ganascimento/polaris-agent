from datetime import UTC, datetime


def today_preamble(now: datetime | None = None) -> str:
    effective = now or datetime.now(UTC)
    return (
        f"Current date: {effective:%Y-%m-%d} ({effective:%A}). "
        "Use this date for any relative date reasoning "
        "('today', 'this month', 'last week', etc.). "
        "Never invent or assume another date."
    )


def with_today(prompt: str, *, now: datetime | None = None) -> str:
    return f"{today_preamble(now=now)}\n\n{prompt}"
