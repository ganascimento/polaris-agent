from __future__ import annotations

from decimal import Decimal

from polaris.market.domain.exceptions import UnknownMarketRateError

KNOWN_KEYS: frozenset[str] = frozenset(
    {
        "cdi_yearly",
        "selic_yearly",
        "inflation_yearly",
        "user_benchmark_pct_of_cdi",
    }
)

_UNIT_FOR: dict[str, str] = {
    "cdi_yearly": "%/year",
    "selic_yearly": "%/year",
    "inflation_yearly": "%/year",
    "user_benchmark_pct_of_cdi": "pct_of_cdi",
}

# Kept in sync with migrations/versions/0006_market_rate_bootstrap.py
DEFAULT_VALUES: dict[str, Decimal] = {
    "cdi_yearly": Decimal("11.50"),
    "selic_yearly": Decimal("11.75"),
    "inflation_yearly": Decimal("4.50"),
    "user_benchmark_pct_of_cdi": Decimal("100.00"),
}


def unit_for(key: str) -> str:
    try:
        return _UNIT_FOR[key]
    except KeyError as exc:
        raise UnknownMarketRateError(key) from exc
