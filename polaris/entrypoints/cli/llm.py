"""CLI subcommands for managing the active LLM configuration.

Heavy LangChain/Pydantic imports stay inside command functions so `polaris --version`
and `polaris --help` don't pay for them.
"""

import time

import typer
from pydantic import BaseModel

from polaris.infra.db.engine import get_session
from polaris.infra.db.enums import LLMProvider

llm_app = typer.Typer(
    no_args_is_help=True,
    add_completion=False,
    help="Manage the active LLM provider, model, and API key.",
)


class _MinimalReply(BaseModel):
    ok: bool
    greeting: str


def _key_status(api_key: str) -> str:
    if not api_key:
        return "not set"
    suffix = api_key[-4:] if len(api_key) >= 4 else api_key
    return f"set (ends with: ...{suffix})"


@llm_app.command("show")
def llm_show() -> None:
    """Show the active LLM configuration (without exposing the API key)."""
    from polaris.entrypoints.cli._console import section, status_badge
    from polaris.infra.llm import LLMConfigService, is_known

    with get_session() as session:
        config = LLMConfigService(session).load_or_default()
        session.commit()
    known = is_known(config.provider, config.model)
    pricing_value = "known" if known else "unknown"
    pricing_hint = (
        "" if known else " — calls will be billed at $0 (update polaris/infra/llm/pricing.py)"
    )
    rows = [
        ("provider", config.provider.value),
        ("model", config.model),
        ("api_key", status_badge(_key_status(config.api_key))),
        ("pricing", status_badge(pricing_value) + pricing_hint),
    ]
    section("LLM", rows)


@llm_app.command("set-provider")
def llm_set_provider(
    provider: LLMProvider = typer.Argument(..., help="openai | anthropic | gemini"),
) -> None:
    """Switch the active LLM provider; model auto-resets to provider default."""
    from polaris.infra.llm import LLMConfigService, default_model_for

    with get_session() as session:
        service = LLMConfigService(session)
        current = service.load_or_default()
        if current.provider == provider:
            typer.echo(f"provider already set to {provider.value} — no change")
            session.commit()
            return
        new_model = default_model_for(provider)
        service.save(provider=provider, model=new_model, api_key=current.api_key)
        session.commit()
    typer.echo(f"provider switched to {provider.value}; model auto-set to {new_model}")
    typer.echo("remember to update LLM api_key with: polaris llm set-key")


@llm_app.command("set-model")
def llm_set_model(
    model_id: str = typer.Argument(..., help="LLM model id (provider-specific)."),
) -> None:
    """Switch the active LLM model id. Warns if model has no pricing entry."""
    from polaris.infra.llm import LLMConfigService, is_known

    if not model_id:
        typer.echo("model_id must not be empty", err=True)
        raise typer.Exit(code=1)
    with get_session() as session:
        service = LLMConfigService(session)
        current = service.load_or_default()
        service.save(provider=current.provider, model=model_id, api_key=current.api_key)
        session.commit()
        known = is_known(current.provider, model_id)
    if known:
        typer.echo(f"model set to {model_id}")
    else:
        typer.echo(
            f"model set to {model_id} (warning: not in pricing table — calls will be billed at $0)"
        )


@llm_app.command("set-key")
def llm_set_key() -> None:
    """Update the LLM api_key via interactive prompt (never as argument)."""
    from polaris.infra.llm import LLMConfigService

    new_key = typer.prompt("API key", hide_input=True, confirmation_prompt=True)
    if not new_key:
        typer.echo("api_key must not be empty", err=True)
        raise typer.Exit(code=1)
    with get_session() as session:
        service = LLMConfigService(session)
        current = service.load_or_default()
        service.save(provider=current.provider, model=current.model, api_key=new_key)
        session.commit()
    suffix = new_key[-4:] if len(new_key) >= 4 else new_key
    typer.echo(f"api_key updated (ends with: ...{suffix})")


@llm_app.command("test")
def llm_test() -> None:
    """Healthcheck the active LLM: small call with structured output, reports tokens/cost."""
    from langchain_core.messages import HumanMessage, SystemMessage

    from polaris.entrypoints.cli._console import console, error, success
    from polaris.infra.llm import (
        BudgetExceededError,
        LLMConfigService,
        StructuredOutputError,
        get_llm,
        structured_output,
        with_today,
    )

    with get_session() as session:
        config = LLMConfigService(session).load_or_default()
        session.commit()
        chat = get_llm("cli_test", session=session)
    messages = [
        SystemMessage(content=with_today("You are a healthcheck.")),
        HumanMessage(content="Reply with ok=true and greeting='hello world'"),
    ]
    start = time.perf_counter()
    try:
        with console.status("[cyan]calling LLM...[/cyan]"):
            reply = structured_output(chat, _MinimalReply, messages, max_retries=0)
    except BudgetExceededError as exc:
        error(f"llm test failed: budget exceeded (current={exc.current_spend} budget={exc.budget})")
        raise typer.Exit(code=1) from exc
    except StructuredOutputError as exc:
        error(f"llm test failed: structured output validation ({exc.last_error})")
        raise typer.Exit(code=1) from exc
    except Exception as exc:
        error(f"llm test failed: {type(exc).__name__}: {exc}")
        raise typer.Exit(code=1) from exc
    latency_ms = int((time.perf_counter() - start) * 1000)
    success(
        f"llm test ok — provider=[cyan]{config.provider.value}[/cyan] "
        f"model=[cyan]{config.model}[/cyan] latency={latency_ms}ms "
        f"greeting={reply.greeting}"
    )
