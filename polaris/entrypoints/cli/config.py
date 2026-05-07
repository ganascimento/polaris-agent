"""CLI subcommand for the aggregate runtime configuration view.

Heavy LLM imports stay inside `config_show` so `polaris --version` / `--help`
don't pay for them.
"""

import typer

from polaris.infra.config import get_settings
from polaris.infra.db.engine import get_session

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
    from polaris.infra.llm import LLMConfigService, get_budget_gate, is_known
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

    from polaris.entrypoints.cli._console import console, section, status_badge

    auth_label = f"{source} ({len(ids)} entries)"
    sections = [
        (
            "LLM",
            [
                ("provider", llm_config.provider.value),
                ("model", llm_config.model),
                ("api_key", status_badge(_api_key_status(llm_config.api_key))),
                ("pricing", status_badge(pricing)),
            ],
        ),
        ("Locale & I18N", [("locale", settings.locale)]),
        (
            "Storage",
            [("data_dir", str(settings.data_dir)), ("timezone", settings.timezone)],
        ),
        ("Logging", [("level", settings.log_level)]),
        (
            "Budget",
            [
                ("monthly_budget_usd", str(settings.llm_monthly_budget_usd)),
                ("current_spend", str(snapshot.current_spend)),
                ("cache_age_seconds", str(snapshot.cache_age_seconds)),
            ],
        ),
        (
            "Auth",
            [("source", status_badge(auth_label))] + ([("sample", sample)] if sample else []),
        ),
        ("STT", [("model_size", settings.stt_model_size)]),
    ]
    for idx, (title, rows) in enumerate(sections):
        if idx > 0:
            console.print()
        section(title, rows)
