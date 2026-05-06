import typer
from dotenv import load_dotenv

load_dotenv()

from polaris import __version__  # noqa: E402
from polaris.cli.config import config_app  # noqa: E402
from polaris.cli.db import db_app  # noqa: E402
from polaris.cli.llm import llm_app  # noqa: E402
from polaris.cli.locale import locale_app  # noqa: E402
from polaris.cli.logs import logs_app  # noqa: E402
from polaris.cli.market import market_app  # noqa: E402
from polaris.cli.stats import stats_app  # noqa: E402
from polaris.cli.users import users_app  # noqa: E402

app = typer.Typer(no_args_is_help=True, add_completion=False)
# Admin subcommands (`users`, `llm`, `config`, `locale`, `market`, `stats`, `logs`, `db`)
# do not run startup migrations from the root callback. `db migrate` invokes
# run_startup_migrations explicitly inside the command itself.
app.add_typer(users_app, name="users")
app.add_typer(llm_app, name="llm")
app.add_typer(config_app, name="config")
app.add_typer(locale_app, name="locale")
app.add_typer(market_app, name="market")
app.add_typer(stats_app, name="stats")
app.add_typer(logs_app, name="logs")
app.add_typer(db_app, name="db")


def _version_callback(value: bool) -> None:
    if value:
        typer.echo(f"polaris {__version__}")
        raise typer.Exit()


@app.callback()
def root(
    ctx: typer.Context,
    version: bool = typer.Option(
        False,
        "--version",
        callback=_version_callback,
        is_eager=True,
        help="Show the polaris version and exit.",
    ),
) -> None:
    from polaris.observability import configure_logging

    # The daemon (`polaris run`) wants full INFO on stdout; admin subcommands
    # only need WARNING+ so their structured output isn't mixed with boot lines.
    stdout_level = None if ctx.invoked_subcommand == "run" else "WARNING"
    configure_logging(stdout_level=stdout_level)


@app.command("run")
def run_command() -> None:
    """Start the Polaris service: auto-migrate then run bot + scheduler."""
    from polaris.db.startup import run_startup_migrations

    try:
        run_startup_migrations()
    except Exception as err:
        raise typer.Exit(code=1) from err

    # Lazy import keeps `polaris --version` and admin subcommands fast.
    from polaris import scheduler as _scheduler
    from polaris.bot import run_bot_sync

    _scheduler.start()
    try:
        run_bot_sync()
    except Exception as err:
        raise typer.Exit(code=1) from err
    finally:
        _scheduler.shutdown()
