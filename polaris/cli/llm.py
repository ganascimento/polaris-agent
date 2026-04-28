"""CLI subcommands for managing the active LLM configuration.

Heavy LangChain/Pydantic imports stay inside command functions so `polaris --version`
and `polaris --help` don't pay for them.
"""

import time

import typer
from pydantic import BaseModel

from polaris.db.engine import get_session
from polaris.db.enums import LLMProvider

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
    from polaris.llm import LLMConfigService, is_known

    with get_session() as session:
        config = LLMConfigService(session).load_or_default()
        session.commit()
    if is_known(config.provider, config.model):
        pricing = "known"
    else:
        pricing = "unknown — calls will be billed at $0 (update polaris/llm/pricing.py to add it)"
    typer.echo(f"provider: {config.provider.value}")
    typer.echo(f"model: {config.model}")
    typer.echo(f"api_key: {_key_status(config.api_key)}")
    typer.echo(f"pricing: {pricing}")


@llm_app.command("set-provider")
def llm_set_provider(
    provider: LLMProvider = typer.Argument(..., help="openai | anthropic | gemini"),
) -> None:
    """Switch the active LLM provider; model auto-resets to provider default."""
    from polaris.llm import LLMConfigService, default_model_for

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
    from polaris.llm import LLMConfigService, is_known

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
    from polaris.llm import LLMConfigService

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

    from polaris.llm import (
        BudgetExceededError,
        LLMConfigService,
        StructuredOutputError,
        get_llm,
        structured_output,
    )

    with get_session() as session:
        config = LLMConfigService(session).load_or_default()
        session.commit()
        chat = get_llm("cli_test", session=session)
    messages = [
        SystemMessage(content="You are a healthcheck."),
        HumanMessage(content="Reply with ok=true and greeting='hello world'"),
    ]
    start = time.perf_counter()
    try:
        reply = structured_output(chat, _MinimalReply, messages, max_retries=0)
    except BudgetExceededError as exc:
        typer.echo(
            f"llm test failed: budget exceeded (current={exc.current_spend} budget={exc.budget})",
            err=True,
        )
        raise typer.Exit(code=1) from exc
    except StructuredOutputError as exc:
        typer.echo(
            f"llm test failed: structured output validation ({exc.last_error})",
            err=True,
        )
        raise typer.Exit(code=1) from exc
    except Exception as exc:  # noqa: BLE001 — CLI healthcheck reports the failure verbatim
        typer.echo(f"llm test failed: {type(exc).__name__}: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    latency_ms = int((time.perf_counter() - start) * 1000)
    typer.echo(
        f"llm test ok: provider={config.provider.value} model={config.model} "
        f"latency={latency_ms}ms greeting={reply.greeting}"
    )
