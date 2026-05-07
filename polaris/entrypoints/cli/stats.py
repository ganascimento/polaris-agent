"""CLI subcommand for LLM usage stats and budget state.

Heavy imports stay inside command functions so `polaris --version`/`--help`
do not pay for them.
"""

import re
from decimal import Decimal

import typer

from polaris.infra.db.engine import get_session
from polaris.infra.llm.budget import get_budget_gate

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
    from rich.table import Table

    from polaris.entrypoints.cli._console import console

    console.print(rf"[bold cyan]\[{header}][/bold cyan]")
    if not items:
        console.print("[dim](no calls)[/dim]")
        return
    table = Table(show_header=True, header_style="dim", box=None, padding=(0, 2, 0, 0))
    table.add_column("name", style="cyan")
    table.add_column("calls", justify="right")
    table.add_column("cost_usd", justify="right", style="green")
    rows = sorted(items.items(), key=lambda kv: (-Decimal(str(kv[1]["cost"])), kv[0]))
    for name, payload in rows:
        table.add_row(name, str(payload["calls"]), str(payload["cost"]))
    console.print(table)


def _print_summary(aggregated: dict) -> None:
    from polaris.entrypoints.cli._console import console, section
    from polaris.infra.llm.usage_stats import top_roles_by_cost

    section(
        "Summary",
        [
            ("reference_month", aggregated["reference_month"]),
            ("total_input_tokens", str(aggregated["total_input_tokens"])),
            ("total_output_tokens", str(aggregated["total_output_tokens"])),
            ("total_cost_usd", str(aggregated["total_cost_usd"])),
            ("call_count", str(aggregated["call_count"])),
            (
                "error_count",
                f"[red]{aggregated['error_count']}[/red]"
                if aggregated["error_count"]
                else str(aggregated["error_count"]),
            ),
        ],
    )
    console.print()
    _print_budget_section()
    console.print()
    _print_top_roles(top_roles_by_cost(aggregated, limit=5))


def _print_top_roles(top: list[dict]) -> None:
    from rich.table import Table

    from polaris.entrypoints.cli._console import console

    console.print(r"[bold cyan]\[Top 5 roles by cost][/bold cyan]")
    if not top:
        console.print("[dim](no calls)[/dim]")
        return
    table = Table(show_header=True, header_style="dim", box=None, padding=(0, 2, 0, 0))
    table.add_column("#", style="dim", justify="right")
    table.add_column("role", style="cyan")
    table.add_column("calls", justify="right")
    table.add_column("cost_usd", justify="right", style="green")
    for rank, entry in enumerate(top, start=1):
        table.add_row(str(rank), entry["role"], str(entry["calls"]), str(entry["cost"]))
    console.print(table)


def _print_budget_section() -> None:
    from polaris.entrypoints.cli._console import section

    snapshot = get_budget_gate().snapshot()
    if snapshot.budget == Decimal("0"):
        pct_str = "[yellow]disabled[/yellow]"
    else:
        pct = int((snapshot.current_spend / snapshot.budget) * 100)
        color = "green" if pct < 70 else ("yellow" if pct < 90 else "red")
        pct_str = f"[{color}]{pct}%[/{color}]"
    section(
        "Budget",
        [
            ("month", snapshot.month.strftime("%Y-%m")),
            ("monthly_budget_usd", str(snapshot.budget)),
            ("current_spend", str(snapshot.current_spend)),
            ("pct_used", pct_str),
            ("cache_age_seconds", str(snapshot.cache_age_seconds)),
        ],
    )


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

    from polaris.infra.llm.usage_stats import aggregate_for_month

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

    from polaris.entrypoints.cli._console import console
    from polaris.infra.llm.usage_stats import recent_errors

    with get_session() as session:
        rows = recent_errors(session, limit=limit, reference_month=month)
    title = f"Recent LLM errors (limit={limit})"
    console.print(rf"[bold cyan]\[{title}][/bold cyan]")
    if not rows:
        console.print("[dim](no errors)[/dim]")
        return
    for r in rows:
        console.print(
            f"[dim]{r['timestamp']}[/dim]  role=[cyan]{r['function_role']}[/cyan]  "
            f"provider={r['provider']}  model={r['model']}  "
            f'error="[red]{r["error"]}[/red]"'
        )
