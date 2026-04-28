"""CLI subcommand for the aggregate runtime configuration view.

Heavy LLM imports stay inside `config_show` so `polaris --version` / `--help`
don't pay for them.
"""

import typer

from polaris.config import get_settings
from polaris.db.engine import get_session

config_app = typer.Typer(
    no_args_is_help=True,
    add_completion=False,
    help="View aggregate runtime configuration.",
)


def _api_key_status(api_key: str) -> str:
    return "set" if api_key else "not set"


@config_app.command("show")
def config_show() -> None:
    """Show the active aggregate configuration (without exposing secrets)."""
    from polaris.llm import LLMConfigService, get_budget_gate, is_known
    from polaris.users.service import AuthorizedUserService

    settings = get_settings()
    with get_session() as session:
        llm_config = LLMConfigService(session).load_or_default()
        session.commit()
        db_ids = AuthorizedUserService(session).list_ids()

    pricing = "known" if is_known(llm_config.provider, llm_config.model) else "unknown"

    if db_ids:
        source = "db"
        ids = db_ids
    elif settings.authorized_telegram_ids:
        source = "env"
        ids = list(settings.authorized_telegram_ids)
    else:
        source = "bootstrap"
        ids = []
    sample = ", ".join(str(i) for i in ids[:3]) + ("..." if len(ids) > 3 else "")

    snapshot = get_budget_gate().snapshot()

    typer.echo("[LLM]")
    typer.echo(f"provider: {llm_config.provider.value}")
    typer.echo(f"model: {llm_config.model}")
    typer.echo(f"api_key: {_api_key_status(llm_config.api_key)}")
    typer.echo(f"pricing: {pricing}")
    typer.echo("")
    typer.echo("[Locale & I18N]")
    typer.echo(f"locale: {settings.locale}")
    typer.echo("")
    typer.echo("[Storage]")
    typer.echo(f"data_dir: {settings.data_dir}")
    typer.echo(f"timezone: {settings.timezone}")
    typer.echo("")
    typer.echo("[Logging]")
    typer.echo(f"level: {settings.log_level}")
    typer.echo("")
    typer.echo("[Budget]")
    typer.echo(f"monthly_budget_usd: {settings.llm_monthly_budget_usd}")
    typer.echo(f"current_spend: {snapshot.current_spend}")
    typer.echo(f"cache_age_seconds: {snapshot.cache_age_seconds}")
    typer.echo("")
    typer.echo("[Auth]")
    typer.echo(f"source: {source} ({len(ids)} entries)")
    if sample:
        typer.echo(f"sample: {sample}")
    typer.echo("")
    typer.echo("[STT]")
    typer.echo(f"model_size: {settings.stt_model_size}")
