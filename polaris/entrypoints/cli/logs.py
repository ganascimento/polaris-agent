"""CLI subcommands for inspecting Polaris logs."""

import os
import shutil

import typer

from polaris.infra.observability import current_log_path

logs_app = typer.Typer(
    no_args_is_help=True,
    add_completion=False,
    help="Inspect Polaris logs.",
)


@logs_app.command("path")
def logs_path() -> None:
    """Print the absolute path to the current log file."""
    typer.echo(str(current_log_path()))


@logs_app.command("view")
def logs_view() -> None:
    """Open the current log in lnav (TUI)."""
    path = current_log_path()
    if not path.exists():
        typer.echo(f"log file not found: {path}", err=True)
        raise typer.Exit(code=1)
    if shutil.which("lnav") is None:
        typer.echo(
            "lnav not found on PATH; install lnav or use 'polaris logs tail'",
            err=True,
        )
        raise typer.Exit(code=1)
    os.execvp("lnav", ["lnav", str(path)])


@logs_app.command("tail")
def logs_tail() -> None:
    """Tail the current log (tail -F; follows rotation)."""
    path = current_log_path()
    if not path.exists():
        typer.echo(f"log file not found: {path}", err=True)
        raise typer.Exit(code=1)
    os.execvp("tail", ["tail", "-F", str(path)])
