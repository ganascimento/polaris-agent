import typer
from dotenv import load_dotenv

load_dotenv()

from polaris import __version__  # noqa: E402

app = typer.Typer(no_args_is_help=True, add_completion=False)


def _version_callback(value: bool) -> None:
    if value:
        typer.echo(f"polaris {__version__}")
        raise typer.Exit()


@app.callback()
def root(
    version: bool = typer.Option(
        False,
        "--version",
        callback=_version_callback,
        is_eager=True,
        help="Show the polaris version and exit.",
    ),
) -> None:
    from polaris.observability import configure_logging

    configure_logging()


@app.command("run")
def run_command() -> None:
    """Start the Polaris service: auto-migrate then run bot + scheduler."""
    from loguru import logger

    from polaris.db.startup import run_startup_migrations

    try:
        run_startup_migrations()
    except Exception as err:
        raise typer.Exit(code=1) from err

    logger.info("polaris run: bot and scheduler will start here in features 07/45")
    import signal

    signal.pause()
