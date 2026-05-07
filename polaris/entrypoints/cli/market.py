"""CLI subcommands for market rate configuration.

Output is hardcoded English (CLI admin convention — feature 16).
"""

from decimal import Decimal, InvalidOperation

import typer

from polaris.infra.db.engine import get_session
from polaris.market.domain.catalog import KNOWN_KEYS
from polaris.market.domain.exceptions import (
    InvalidMarketRateValueError,
    UnknownMarketRateError,
)
from polaris.market.service import MarketRateService

market_app = typer.Typer(
    no_args_is_help=True,
    add_completion=False,
    help="Market rate configuration (used by Investments agent in debate).",
)


@market_app.command("show")
def market_show() -> None:
    """List all market rates."""
    with get_session() as session:
        rates = MarketRateService(session).list_all()
    if not rates:
        typer.echo("no market rates configured")
        return
    for rate in rates:
        typer.echo(f"{rate.key}: {rate.value} {rate.unit}  (updated {rate.updated_at.isoformat()})")


@market_app.command("set")
def market_set(
    key: str = typer.Argument(...),
    value: str = typer.Argument(...),
) -> None:
    """Update a market rate value."""
    try:
        parsed = Decimal(value)
    except InvalidOperation as exc:
        raise typer.BadParameter("Value must be a number.") from exc

    with get_session() as session:
        try:
            rate = MarketRateService(session).update_rate(key, parsed)
            session.commit()
        except UnknownMarketRateError as exc:
            session.rollback()
            raise typer.BadParameter(
                f"Unknown key: {key}. Known: {', '.join(sorted(KNOWN_KEYS))}."
            ) from exc
        except InvalidMarketRateValueError as exc:
            session.rollback()
            raise typer.BadParameter("Value must be positive.") from exc

    typer.echo(f"updated {rate.key} = {rate.value} {rate.unit}")
