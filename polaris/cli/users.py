import typer

from polaris.db.engine import get_session
from polaris.users.service import AuthorizedUserService

users_app = typer.Typer(
    no_args_is_help=True,
    add_completion=False,
    help="Manage authorized Telegram users.",
)


@users_app.command("list")
def users_list() -> None:
    """List authorized Telegram users."""
    with get_session() as session:
        rows = AuthorizedUserService(session).list_all()
    if not rows:
        typer.echo("no authorized users in DB")
        return
    for row in rows:
        label = row.label or "-"
        typer.echo(
            f"telegram_user_id={row.telegram_user_id} label={label} "
            f"created_at={row.created_at.isoformat()}"
        )


@users_app.command("add")
def users_add(
    telegram_user_id: int = typer.Argument(..., help="Telegram user id (numeric)."),
    label: str | None = typer.Option(None, "--label", help="Optional label (e.g., device name)."),
) -> None:
    """Authorize a Telegram user id."""
    with get_session() as session:
        AuthorizedUserService(session).add(telegram_user_id, label)
        session.commit()
    suffix = f" ({label})" if label else ""
    typer.echo(f"authorized telegram_user_id={telegram_user_id}{suffix}")


@users_app.command("remove")
def users_remove(
    telegram_user_id: int = typer.Argument(..., help="Telegram user id (numeric)."),
) -> None:
    """Revoke authorization for a Telegram user id."""
    with get_session() as session:
        removed = AuthorizedUserService(session).remove(telegram_user_id)
        session.commit()
    if removed:
        typer.echo(f"removed telegram_user_id={telegram_user_id}")
    else:
        typer.echo(f"telegram_user_id={telegram_user_id} was not authorized")
