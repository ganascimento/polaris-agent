"""CLI subcommands for database maintenance.

Heavy imports stay inside command functions so `polaris --version`/`--help`
do not pay for them.
"""

from pathlib import Path

import typer

from polaris.db.maintenance import manual_backup, restore_from, rollback_one
from polaris.db.startup import run_startup_migrations

db_app = typer.Typer(
    no_args_is_help=True,
    add_completion=False,
    help="Database maintenance operations.",
)


@db_app.command("migrate")
def db_migrate() -> None:
    """Run pending Alembic migrations (alembic upgrade head)."""
    try:
        run_startup_migrations()
    except Exception as exc:  # noqa: BLE001 — boundary report
        typer.echo(f"migration failed: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    typer.echo("database migrated to head")


@db_app.command("rollback")
def db_rollback(
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip the confirmation prompt."),
) -> None:
    """Downgrade by one Alembic revision (alembic downgrade -1)."""
    if not yes:
        confirmed = typer.confirm(
            "downgrade by one revision (last migration will be reverted)?",
            default=False,
        )
        if not confirmed:
            typer.echo("aborted")
            return
    try:
        backup_path = rollback_one()
    except Exception as exc:  # noqa: BLE001 — boundary report
        typer.echo(
            f"rollback failed: {exc}; restore via 'polaris db restore <pre-rollback path>'",
            err=True,
        )
        raise typer.Exit(code=1) from exc
    typer.echo(f"rolled back one revision (pre-rollback backup: {backup_path})")


@db_app.command("backup")
def db_backup() -> None:
    """Create a manual SQLite backup under DATA_DIR/backups/."""
    try:
        path = manual_backup()
    except FileNotFoundError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(code=1) from exc
    typer.echo(f"backup created: {path}")


@db_app.command("restore")
def db_restore(
    file: Path = typer.Argument(..., help="Path to a SQLite backup to restore from."),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip the confirmation prompt."),
) -> None:
    """Restore the database from a backup file (interactive confirmation)."""
    file = file.resolve()
    if not yes:
        confirmed = typer.confirm(
            f"this will REPLACE the current database with {file}. continue?",
            default=False,
        )
        if not confirmed:
            typer.echo("aborted")
            return
    try:
        pre_restore = restore_from(file)
    except FileNotFoundError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(code=1) from exc
    suffix = (
        f" (pre-restore backup: {pre_restore})"
        if pre_restore
        else " (no pre-restore backup: previous DB missing)"
    )
    typer.echo(f"database restored from {file}{suffix}")
