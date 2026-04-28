# Tasks — Feature 16: cli_llm_config

## Antes de Começar

Leia antes de escrever qualquer linha:

- `.specs/features/16_cli_llm_config/spec.md`
- `CLAUDE.md`:
  - "Camadas — controller / service / domain / repository" — CLI controller; commit em entrypoint
  - "Convenções de código" — output da CLI **hardcoded em inglês**
  - "Convenções de código / LLM" — `llm test` passa pelo wrapper completo (gate + usage + retry — todos cabeados em `get_llm`)
- `.specs/prd.md` [§7.5.6.2 Configuração do LLM](../../prd.md#7562-configuração-do-llm) — comandos canônicos
- `.specs/prd.md` [§7.5.6.6 Manutenção](../../prd.md#7566-manutenção) — `config show`
- `.specs/prd.md` [§7.5.6.7 Persistência e precedência](../../prd.md#7567-persistência-e-precedência-de-configuração)
- `polaris/llm/service.py` (feature 09) — `LLMConfigService.load_or_default()`, `.save()`
- `polaris/llm/defaults.py` (feature 09) — `default_model_for(provider)`
- `polaris/llm/pricing.py` (feature 11) — `is_known(provider, model)`
- `polaris/llm/factory.py` (features 10/12/13) — `get_llm("cli_test")` cabea callbacks; `llm test` consome
- `polaris/llm/structured.py` (feature 14) — `structured_output(...)` consumido por `llm test`
- `polaris/llm/budget.py` (feature 13) — `BudgetExceededError` + `BudgetSnapshot` (consumido por `config show`)
- `polaris/users/service.py` (feature 15) — `AuthorizedUserService.list_ids()` (consumido por `config show`)
- `polaris/cli/main.py` — `app` raiz onde `add_typer` é chamado
- `polaris/cli/users.py` (feature 15) — referência de padrão CLI
- `tests/integration/cli/test_cli_users.py` (feature 15) — fixture `_cli_db` reusável
- `.specs/state.md` — confirma deps `09`, `11`, `13`, `14`, `15`

Não ler:

- Specs do bloco 1.4 (`tools/`) — `get_llm_config` em `system` group é feature 39; **espelha** esta CLI mas trabalho é separado.
- Specs do bloco 1.6/1.7 — ortogonais.

---

## Plano de Execução

TDD aplica. 5 subcomandos do `llm` + 1 do `config` = 6 superfícies; cada um tem 2-5 testes. Dois grupos sequenciais.

- **Grupo 1 — testes** (sequencial, **pausa para aprovação**): `tests/integration/cli/test_cli_llm.py` + `test_cli_config.py`. Pausa.
- **Grupo 2 — implementação** (após aprovação): `polaris/cli/llm.py` + `polaris/cli/config.py` + ajuste em `polaris/cli/main.py`.

---

### Grupo 1 — Testes (um agente)

**Tarefa:** escrever os 2 arquivos de teste cobrindo cada subcomando.

1. Reusar fixture `_cli_db` da feature 15 (mover para `tests/integration/cli/conftest.py` se ainda local) para isolar DB. Adicionar fixture autouse `_clear_settings_cache`.

2. `tests/integration/cli/test_cli_llm.py`:
   - Imports:
     ```python
     from datetime import date
     from decimal import Decimal
     from unittest.mock import MagicMock, patch

     import pytest
     from pydantic import BaseModel
     from typer.testing import CliRunner

     from polaris.cli.main import app
     from polaris.db.engine import get_session
     from polaris.db.enums import LLMProvider
     from polaris.llm import (
         BudgetExceededError,
         LLMConfigService,
         LLMUsageRepository,
         StructuredOutputError,
     )
     ```

   - Helper `_persist(session, provider, model, key)` chama `LLMConfigService(session).save(...)` + commit.

   - Casos `polaris llm show`:
     - `test_llm_show_known_pricing` — provider anthropic + claude-sonnet-4-6; output contém `"pricing: known"`, `"api_key: set"`, `"ends with: ..."` mostrando últimos 4 chars.
     - `test_llm_show_unknown_pricing_warns` — `_persist(..., "openai", "gpt-99", "sk-x")`; output contém `"pricing: unknown"`.
     - `test_llm_show_loads_default_when_db_empty` — DB vazio; `monkeypatch.setenv("LLM_PROVIDER","openai")`, `LLM_API_KEY="sk-test"`; runner; exit 0; output mostra `provider: openai`, `model: gpt-4o-mini`.

   - Casos `polaris llm set-provider`:
     - `test_set_provider_changes_model_to_default` — pré-popular openai/gpt-4o-mini; `runner.invoke(app, ["llm","set-provider","anthropic"])`; exit 0; output contém `"provider switched to anthropic"` e `"claude-sonnet-4-6"`; após, `LLMConfigService(session).load_or_default()` retorna provider anthropic, model claude-sonnet-4-6.
     - `test_set_provider_same_no_op` — pré-popular anthropic; runner `set-provider anthropic`; output `"already set to anthropic"`.
     - `test_set_provider_invalid` — runner `set-provider mistral`; exit != 0; stderr Typer error.
     - `test_set_provider_does_not_call_get_llm` — patchar `polaris.llm.factory.get_llm` spy; runner; spy não chamado.

   - Casos `polaris llm set-model`:
     - `test_set_model_known` — pré-popular openai; `set-model gpt-4o`; output `"model set to gpt-4o"`; sem warning de pricing.
     - `test_set_model_unknown_warns` — `set-model gpt-99`; output contém `"warning: not in pricing table"`; mas exit 0 e modelo persiste.
     - `test_set_model_persists` — query DB confirma após.

   - Casos `polaris llm set-key`:
     - `test_set_key_via_input` — `runner.invoke(app, ["llm","set-key"], input="sk-newkey-1234567890\nsk-newkey-1234567890\n")`; exit 0; output contém `"...7890"` e **não** `"sk-newkey-1234567890"`.
     - `test_set_key_persists` — após, `service.load_or_default().api_key == "sk-newkey-1234567890"`.
     - `test_set_key_does_not_log_value` — sink loguru; nenhum log contém a key literal.
     - `test_set_key_empty_rejected` — input `\n\n` (vazio confirmado vazio); exit != 0 ou re-prompt; output contém erro/aviso.

   - Casos `polaris llm test`:
     - Helper `_minimal_reply_class()` retorna a classe `_MinimalReply` espelhada à do código de produção (importar de `polaris.cli.llm` quando disponível).
     - `test_llm_test_success_path` — pré-popular config; patchar `polaris.cli.llm.structured_output` para retornar `_MinimalReply(ok=True, greeting="hello")`; runner; exit 0; output contém `"llm test ok"`, `"greeting=hello"`, `"latency="`.
     - `test_llm_test_budget_exceeded` — `side_effect=BudgetExceededError(current_spend=Decimal("6"), budget=Decimal("5"), month=date(2026,4,1), reset_date=date(2026,5,1))`; exit 1; stderr `"budget exceeded"`, `"6"`, `"5"`.
     - `test_llm_test_structured_output_error` — `side_effect=StructuredOutputError("fail", attempts=3, last_error=ValueError("bad"), schema=_MinimalReply)`; exit 1; stderr `"structured output validation"` e `"bad"`.
     - `test_llm_test_other_failure` — `side_effect=Exception("dns")` (proxy de NetworkError); exit 1; stderr contém `"Exception"` e `"dns"`.
     - `test_llm_test_records_usage` — patchar `structured_output` retornando sucesso; **não patchar callback**; após, `select(func.count()).select_from(LLMUsageModel).scalar()` >= 1. (Os callbacks fizeram registro.)
     - `test_llm_test_does_not_hit_real_provider` — `respx_mock` strict; comando; nenhum request real (callback persists em DB local; LangChain runnable mockado).

3. `tests/integration/cli/test_cli_config.py`:
   - `test_config_show_all_sections_present` — output contém headers `"[LLM]"`, `"[Locale & I18N]"`, `"[Storage]"`, `"[Logging]"`, `"[Budget]"`, `"[Auth]"`, `"[STT]"`.
   - `test_config_show_does_not_leak_api_key` — pré-popular config com `api_key="sk-secretvalue"`; output não contém `"sk-secretvalue"`.
   - `test_config_show_does_not_leak_telegram_token` — `setenv("TELEGRAM_BOT_TOKEN", "1234567890:abc")`; output não contém `"1234567890:abc"`.
   - `test_config_show_auth_source_db_with_sample` — pré-popular 4 authorized_user rows; output `"source: db (4 entries)"` e `"sample: 1234, 5678, 9012"` (3 primeiros) — verificar a regra de truncamento.
   - `test_config_show_auth_source_env_when_db_empty` — DB vazio + `setenv("AUTHORIZED_TELEGRAM_IDS","100,200")`; output `"source: env (2 entries)"`.
   - `test_config_show_auth_no_users_says_none` — DB vazio + env vazio; output `"source: bootstrap (0 entries)"` ou similar.
   - `test_config_show_budget_snapshot` — pré-popular `llm_usage` com `cost_estimate` total = 1.234567; chamar `BudgetGate._refresh_from_db` ou aceitar fallback; output `"monthly_budget_usd: 5"` e `"current_spend: 1.234567"`.
   - `test_config_show_does_not_call_llm` — patchar `get_llm` spy; runner; spy não invocado.
   - `test_config_show_subcommand_does_not_run_migrations` — patchar `polaris.db.startup.run_startup_migrations` spy; runner; spy 0×.

4. Convenções dos testes:
   - Reset de `get_settings.cache_clear()` em fixture autouse.
   - **`respx_mock` strict** ativo (já default no conftest 70).
   - `CliRunner` com `mix_stderr=False` (Typer default já separa stdout/stderr).
   - Sink loguru autouse para captura.

5. **Parar após criar testes.** Aguardar aprovação.

---

### Grupo 2 — Implementação (um agente, após aprovação)

**Tarefa:** implementar `polaris/cli/llm.py`, `polaris/cli/config.py`, modificar `polaris/cli/main.py`.

1. `polaris/cli/llm.py`:
   ```python
   import time

   import typer
   from langchain_core.messages import HumanMessage, SystemMessage
   from loguru import logger
   from pydantic import BaseModel

   from polaris.db.engine import get_session
   from polaris.db.enums import LLMProvider
   from polaris.llm import (
       BudgetExceededError,
       LLMConfigService,
       StructuredOutputError,
       cost_estimate,
       default_model_for,
       get_llm,
       is_known,
       structured_output,
   )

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
       with get_session() as session:
           config = LLMConfigService(session).load_or_default()
           session.commit()  # may have persisted bootstrap default
       known = "known" if is_known(config.provider, config.model) else (
           "unknown — calls will be billed at $0 (update polaris/llm/pricing.py to add it)"
       )
       typer.echo(f"provider: {config.provider.value}")
       typer.echo(f"model: {config.model}")
       typer.echo(f"api_key: {_key_status(config.api_key)}")
       typer.echo(f"pricing: {known}")


   @llm_app.command("set-provider")
   def llm_set_provider(
       provider: LLMProvider = typer.Argument(..., help="openai | anthropic | gemini"),
   ) -> None:
       """Switch the active LLM provider; model auto-resets to provider default."""
       with get_session() as session:
           service = LLMConfigService(session)
           current = service.load_or_default()
           if current.provider == provider:
               typer.echo(f"provider already set to {provider.value} — no change")
               return
           default_model = default_model_for(provider)
           service.save(provider=provider, model=default_model, api_key=current.api_key)
           session.commit()
       typer.echo(f"provider switched to {provider.value}; model auto-set to {default_model}")
       typer.echo("remember to update LLM api_key with: polaris llm set-key")


   @llm_app.command("set-model")
   def llm_set_model(model_id: str = typer.Argument(..., help="LLM model id (provider-specific).")) -> None:
       """Switch the active LLM model id. Warns if model has no pricing entry."""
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
               f"llm test failed: structured output validation ({exc.last_error})", err=True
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
   ```

2. `polaris/cli/config.py`:
   ```python
   import typer
   from sqlalchemy import func, select

   from polaris.config import get_settings
   from polaris.db.engine import get_session
   from polaris.db.models.authorized_user import AuthorizedUserModel
   from polaris.llm import LLMConfigService, get_budget_gate, is_known
   from polaris.users.service import AuthorizedUserService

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
       settings = get_settings()
       with get_session() as session:
           llm_config = LLMConfigService(session).load_or_default()
           session.commit()
           db_ids = AuthorizedUserService(session).list_ids()
       known = "known" if is_known(llm_config.provider, llm_config.model) else "unknown"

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

       gate = get_budget_gate()
       try:
           gate.check_or_raise()
       except Exception:
           pass
       snapshot = gate.snapshot()

       typer.echo("[LLM]")
       typer.echo(f"provider: {llm_config.provider.value}")
       typer.echo(f"model: {llm_config.model}")
       typer.echo(f"api_key: {_api_key_status(llm_config.api_key)}")
       typer.echo(f"pricing: {known}")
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
   ```

3. Modificar `polaris/cli/main.py`:
   ```python
   from polaris.cli.config import config_app
   from polaris.cli.llm import llm_app
   from polaris.cli.users import users_app

   ...
   app.add_typer(users_app, name="users")
   app.add_typer(llm_app, name="llm")
   app.add_typer(config_app, name="config")
   ```
   Comentário inline (uma linha) no callback `root` documentando que subcomandos administrativos (`users`, `llm`, `config`) **não** disparam `run_startup_migrations()`.

4. Validar:
   - `pytest tests/integration/cli -v` — todos passam.
   - `pytest` (suíte completa) — passa.
   - `ruff check polaris tests` — limpo.
   - Smoke manual:
     - `polaris llm show` em DB vazio + env preenchido → mostra defaults + persiste.
     - `polaris llm set-provider anthropic` → muda + ajusta modelo automaticamente.
     - `polaris llm set-key` (interativo) → atualiza key.
     - `polaris config show` → todos os blocos presentes.

**Convenções obrigatórias:**

- Código em inglês. Output da CLI em inglês.
- **`api_key` jamais em log/stdout cru** — só `set/not set` + últimos 4 chars no `show`/`set-key` (auxílio visual sem expor a key inteira).
- **`llm test` captura `Exception` genérico** apenas no boundary CLI — comentário inline justifica.
- Subcomandos `llm`/`config` não disparam migrate.
- Reusar `is_known` da feature 11 (não reimplementar).
- `set-provider` automaticamente ajusta para `default_model_for(novo_provider)` — atalho do PRD.
- `_key_status`/`_api_key_status` extraídos para evitar duplicar lógica entre `show` (llm.py) e `show` (config.py).

---

## Condição de Conclusão

- Todos os critérios de aceitação do `spec.md` satisfeitos.
- `pytest` (suíte completa) passa.
- `ruff check polaris tests` passa.
- Smoke manual de cada subcomando.
- Atualizar `.specs/state.md`: setar `16_cli_llm_config` para `concluida`.
- Registrar em `.specs/notes.md`:
  - **`set-provider` ajusta modelo automaticamente** — mantém pareamento provider/modelo válido. Se uma feature futura preferir "manter modelo do antigo provider", revisitar.
  - **`llm test` consome budget real** — em produção, é chamada de verdade; em CI/testes, mockada.
  - **`config show` é read-only**; não persiste nada (exceto o efeito colateral do `LLMConfigService.load_or_default()` ao bootstrap a partir do env, se DB vazio).
  - Output em inglês — alinhado com convenção CLI; tradução é só pra UX do bot (i18n feature 42).
