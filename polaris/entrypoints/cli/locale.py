"""CLI subcommands for managing the active locale.

`show` reports the active locale plus its source (db | env | default);
`set` validates against `SUPPORTED_LOCALES` and persists to `locale_config`.
Output is hardcoded English (CLI admin convention — feature 16).
"""

import typer

from polaris.infra.config import get_settings
from polaris.infra.db.engine import get_session
from polaris.infra.i18n.repository import LocaleConfigRepository
from polaris.infra.i18n.service import LocaleConfigService
from polaris.infra.i18n.translator import SUPPORTED_LOCALES

locale_app = typer.Typer(
    no_args_is_help=True,
    add_completion=False,
    help="Locale configuration commands.",
)


@locale_app.command("show")
def locale_show() -> None:
    """Show the active locale and its source (db | env | default)."""
    with get_session() as session:
        existing = LocaleConfigRepository(session).load()
    if existing is not None:
        typer.echo(f"locale: {existing.locale} (source: db)")
        return
    settings = get_settings()
    # `env_ignore_empty` collapses an unset/empty LOCALE to the Settings default
    # (`pt-BR`); we still want to distinguish "operator set LOCALE" from "fell
    # back to default", so we re-read the raw env via `os.environ`.
    import os

    raw_env = os.environ.get("LOCALE", "").strip()
    if raw_env:
        typer.echo(f"locale: {settings.locale} (source: env)")
    else:
        typer.echo(f"locale: {settings.locale} (source: default)")


@locale_app.command("set")
def locale_set(locale: str = typer.Argument(...)) -> None:
    """Set the active locale and persist to locale_config."""
    if locale not in SUPPORTED_LOCALES:
        raise typer.BadParameter(
            f"Unsupported locale: {locale}. Supported: {', '.join(sorted(SUPPORTED_LOCALES))}."
        )
    with get_session() as session:
        try:
            LocaleConfigService(session).set(locale)
            session.commit()
        except Exception:
            session.rollback()
            raise
    typer.echo(f"Locale set to {locale}.")
