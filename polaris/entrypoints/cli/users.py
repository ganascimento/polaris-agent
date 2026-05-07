import typer

from polaris.infra.db.engine import get_session
from polaris.users.service import AuthorizedUserService

users_app = typer.Typer(
    no_args_is_help=True,
    add_completion=False,
    help="Manage authorized Telegram users.",
)


@users_app.command("list")
def users_list() -> None:
    """List authorized Telegram users."""
    from rich.table import Table

    from polaris.entrypoints.cli._console import console, warning

    with get_session() as session:
        rows = AuthorizedUserService(session).list_all()
    if not rows:
        warning("no authorized users in DB")
        return
    table = Table(title="Authorized users", title_style="bold cyan", title_justify="left")
    table.add_column("telegram_user_id", style="cyan", no_wrap=True)
    table.add_column("label")
    table.add_column("created_at", style="dim")
    for row in rows:
        table.add_row(
            str(row.telegram_user_id),
            row.label or "[dim]-[/dim]",
            row.created_at.isoformat(timespec="seconds"),
        )
    console.print(table)


@users_app.command("add")
def users_add(
    telegram_user_id: int = typer.Argument(..., help="Telegram user id (numeric)."),
    label: str | None = typer.Option(None, "--label", help="Optional label (e.g., device name)."),
) -> None:
    """Authorize a Telegram user id."""
    from polaris.entrypoints.cli._console import success

    with get_session() as session:
        AuthorizedUserService(session).add(telegram_user_id, label)
        session.commit()
    suffix = f" ({label})" if label else ""
    success(f"authorized telegram_user_id={telegram_user_id}{suffix}")


@users_app.command("remove")
def users_remove(
    telegram_user_id: int = typer.Argument(..., help="Telegram user id (numeric)."),
) -> None:
    """Revoke authorization for a Telegram user id."""
    from polaris.entrypoints.cli._console import success, warning

    with get_session() as session:
        removed = AuthorizedUserService(session).remove(telegram_user_id)
        session.commit()
    if removed:
        success(f"removed telegram_user_id={telegram_user_id}")
    else:
        warning(f"telegram_user_id={telegram_user_id} was not authorized")
