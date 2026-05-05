"""CLI subcommand for LLM usage stats and budget state.

Heavy imports stay inside command functions so `polaris --version`/`--help`
do not pay for them.
"""

import re
from decimal import Decimal

import typer

from polaris.db.engine import get_session
from polaris.llm.budget import get_budget_gate

stats_app = typer.Typer(
    no_args_is_help=False,
    invoke_without_command=True,
    add_completion=False,
    help="LLM usage stats and budget state.",
)

_MONTH_RE = re.compile(r"^\d{4}-\d{2}$")


def _validate_month(month: str | None) -> None:
    if month is None:
        return
    if not _MONTH_RE.match(month):
        typer.echo("month must be YYYY-MM (e.g. 2026-04)", err=True)
        raise typer.Exit(code=2)
    year, mm = month.split("-")
    if not (1 <= int(mm) <= 12):
        typer.echo("month must be YYYY-MM (e.g. 2026-04)", err=True)
        raise typer.Exit(code=2)
    int(year)  # already matched \d{4}


def _print_breakdown(header: str, items: dict) -> None:
    typer.echo(header)
    if not items:
        typer.echo("(no calls)")
        return
    rows = sorted(items.items(), key=lambda kv: (-Decimal(str(kv[1]["cost"])), kv[0]))
    for name, payload in rows:
        typer.echo(f"{name}  calls={payload['calls']}  cost_usd={payload['cost']}")


def _print_summary(aggregated: dict) -> None:
    from polaris.llm.usage_stats import top_roles_by_cost

    typer.echo("[Summary]")
    typer.echo(f"reference_month: {aggregated['reference_month']}")
    typer.echo(f"total_input_tokens: {aggregated['total_input_tokens']}")
    typer.echo(f"total_output_tokens: {aggregated['total_output_tokens']}")
    typer.echo(f"total_cost_usd: {aggregated['total_cost_usd']}")
    typer.echo(f"call_count: {aggregated['call_count']}")
    typer.echo(f"error_count: {aggregated['error_count']}")
    typer.echo("")
    _print_budget_section()
    typer.echo("")
    typer.echo("[Top 5 roles by cost]")
    top = top_roles_by_cost(aggregated, limit=5)
    if not top:
        typer.echo("(no calls)")
        return
    for rank, entry in enumerate(top, start=1):
        typer.echo(f"{rank}. {entry['role']}  calls={entry['calls']}  cost_usd={entry['cost']}")


def _print_budget_section() -> None:
    snapshot = get_budget_gate().snapshot()
    if snapshot.budget == Decimal("0"):
        pct = "disabled"
    else:
        pct = f"{int((snapshot.current_spend / snapshot.budget) * 100)}%"
    typer.echo("[Budget]")
    typer.echo(f"month: {snapshot.month.strftime('%Y-%m')}")
    typer.echo(f"monthly_budget_usd: {snapshot.budget}")
    typer.echo(f"current_spend: {snapshot.current_spend}")
    typer.echo(f"pct_used: {pct}")
    typer.echo(f"cache_age_seconds: {snapshot.cache_age_seconds}")


@stats_app.callback()
def stats_default(
    ctx: typer.Context,
    month: str = typer.Option(None, "--month", help="Filter by YYYY-MM."),
    by_role: bool = typer.Option(False, "--by-role", help="Breakdown by function_role."),
    by_model: bool = typer.Option(False, "--by-model", help="Breakdown by model."),
) -> None:
    """Show monthly LLM usage stats (default: current month summary)."""
    if ctx.invoked_subcommand is not None:
        return
    if by_role and by_model:
        typer.echo("--by-role and --by-model are mutually exclusive", err=True)
        raise typer.Exit(code=2)
    _validate_month(month)

    from polaris.llm.usage_stats import aggregate_for_month

    with get_session() as session:
        aggregated = aggregate_for_month(session, reference_month=month)

    if by_role:
        _print_breakdown(f"[Roles for {aggregated['reference_month']}]", aggregated["by_role"])
        return
    if by_model:
        _print_breakdown(f"[Models for {aggregated['reference_month']}]", aggregated["by_model"])
        return
    _print_summary(aggregated)


@stats_app.command("budget")
def stats_budget() -> None:
    """Show current budget gate state (cache snapshot)."""
    _print_budget_section()


@stats_app.command("errors")
def stats_errors(
    limit: int = typer.Option(20, "--limit", min=1, max=200, help="Max rows to show."),
    month: str = typer.Option(None, "--month", help="Filter by YYYY-MM."),
) -> None:
    """List recent failed LLM calls (rows with error)."""
    _validate_month(month)

    from polaris.llm.usage_stats import recent_errors

    with get_session() as session:
        rows = recent_errors(session, limit=limit, reference_month=month)
    typer.echo(f"[Recent LLM errors (limit={limit})]")
    if not rows:
        typer.echo("(no errors)")
        return
    for r in rows:
        typer.echo(
            f"{r['timestamp']}  role={r['function_role']}  "
            f"provider={r['provider']}  model={r['model']}  "
            f'error="{r["error"]}"'
        )
