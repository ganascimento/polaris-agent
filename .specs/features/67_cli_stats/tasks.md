# Tasks — Feature 67: cli_stats

## Antes de Começar

Leia antes de escrever qualquer linha:

- `.specs/features/67_cli_stats/spec.md`
- `CLAUDE.md`:
  - "Camadas — controller / service / domain / repository" — CLI = controller; lê via helper em `llm/usage_stats.py`
  - "Convenções de código / Estilo" — output da CLI **hardcoded em inglês**
  - "Convenções de código / Defensive programming" — só validar fronteira (input do `--month`)
  - "Convenções de código / Estilo / Sem comentários explicando o óbvio"
- `.specs/prd.md` [§7.5.6.5 Stats / observabilidade](../../prd.md#7565-stats--observabilidade) — comandos canônicos
- `.specs/prd.md` [§7.5.9 Controle de orçamento](../../prd.md#759-controle-de-orçamento-de-llm) — `BudgetSnapshot`
- `.specs/schema.md` [`llm_usage`](../../schema.md#llm_usage) — colunas exatas
- `polaris/llm/usage_stats.py` (feature 12) — `aggregate_for_month`, `_fmt_cost`, `_parse_month`
- `polaris/llm/budget.py` (feature 13) — `get_budget_gate()`, `BudgetSnapshot`, `_reset_for_tests`
- `polaris/cli/users.py` + `polaris/cli/llm.py` + `polaris/cli/config.py` (features 15/16) — padrões de `Typer` admin (lazy imports, sem auto-migrate)
- `polaris/cli/main.py` (features 00/06) — onde registrar `app.add_typer(stats_app, name="stats")`
- `polaris/db/models/llm_usage.py` (feature 12) — colunas para `recent_errors`
- `polaris/tools/system.py::_get_llm_stats` (feature 39) — referência de como `aggregate_for_month` já é consumido (consistência com tool LLM)
- `tests/integration/cli/test_cli_users.py` (feature 15) — fixture `_cli_db` exemplar
- `.specs/notes.md` — em particular **"Subcomandos administrativos da CLI não disparam `run_startup_migrations`"** (Padrões reutilizáveis)
- `.specs/state.md` — confirma deps `12`, `13`

Não ler:

- Specs de features 68/69 — independentes na implementação (compartilham só o `polaris/cli/main.py` no registro do `add_typer`).

---

## Plano de Execução

TDD aplica. Escopo coeso (1 sub-app + 2 helpers). **Dois grupos sequenciais**:

- **Grupo 1 — testes** (sequencial, **pausa para aprovação**): unit do `top_roles_by_cost`, integration do `recent_errors`, integration de CLI cobrindo cada modo.
- **Grupo 2 — implementação** (após aprovação): helpers em `polaris/llm/usage_stats.py` + `polaris/cli/stats.py` + registro em `polaris/cli/main.py`.

Sem paralelização: implementação é pequena e o helper precisa estar pronto antes do CLI consumir.

---

### Grupo 1 — Testes (um agente)

**Tarefa:** escrever todos os testes sem implementar produção.

1. Estrutura:
   - `tests/unit/llm/__init__.py` (criar se não existir).
   - `tests/integration/llm/__init__.py` (criar se não existir).
   - `tests/integration/cli/__init__.py` já existe pela feature 15.

2. `tests/unit/llm/test_usage_stats_top_roles.py`:
   - Importa `from polaris.llm.usage_stats import top_roles_by_cost`.
   - `test_top_roles_by_cost_returns_top_n_sorted_desc`: input `{"by_role": {"a": {"calls": 1, "cost": "0.05"}, "b": {"calls": 2, "cost": "0.30"}, "c": {"calls": 3, "cost": "0.10"}, ...}}` (7 entries); `limit=3`; resultado tem 3 elementos ordenados por custo desc.
   - `test_top_roles_by_cost_handles_empty_dict`: `top_roles_by_cost({"by_role": {}})` → `[]`.
   - `test_top_roles_by_cost_tiebreak_by_name`: `{"x": {"calls":1,"cost":"0.10"}, "a": {"calls":1,"cost":"0.10"}}` → `[{"role":"a",...},{"role":"x",...}]` (alfabética).
   - `test_top_roles_by_cost_decimal_safety`: custos como string `"0.000123"` vs `"0.0009"`; resultado ordena `"0.0009"` antes de `"0.000123"` (Decimal, não lex).
   - `test_top_roles_by_cost_default_limit_is_5`: input com 7 entries; sem `limit` → 5 elementos.

3. `tests/integration/llm/test_usage_stats_errors.py`:
   - Fixture `integration_db_session` (já existe).
   - Helper local `_seed_llm_usage(session, *, role, error, ts)` que faz `session.add(LLMUsageModel(...))`.
   - `test_recent_errors_returns_only_failures`: 3 sucessos (error=None) + 2 falhas; `recent_errors(session)` → 2.
   - `test_recent_errors_orders_desc_by_timestamp`: 2 falhas em t1 e t2 (t2 > t1); resultado começa em t2.
   - `test_recent_errors_truncates_long_error_msg`: erro de 500 chars; resultado tem 200 chars + `...`.
   - `test_recent_errors_filters_by_month`: 1 falha em mês corrente, 1 em mês anterior; `reference_month=<corrente>` retorna só 1.
   - `test_recent_errors_empty_returns_empty_list`: DB vazio → `[]`.
   - `test_recent_errors_respects_limit`: 5 falhas, `limit=2` → 2 (mais recentes).

4. `tests/integration/cli/test_cli_stats.py`:
   - Importa `from typer.testing import CliRunner` e `from polaris.cli.main import app`.
   - Fixture `_cli_db(tmp_path, monkeypatch)`:
     - `monkeypatch.setenv("DATA_DIR", str(tmp_path))`; `monkeypatch.setenv("TELEGRAM_BOT_TOKEN","x")`; `monkeypatch.setenv("LLM_API_KEY","x")`; `monkeypatch.setenv("LLM_MONTHLY_BUDGET_USD","5")`.
     - `from polaris.config import get_settings; get_settings.cache_clear()`.
     - `from polaris.llm.budget import _reset_for_tests; _reset_for_tests()`.
     - `alembic upgrade head` apontando pra `tmp_path/polaris.sqlite` via `Config("alembic.ini")` + `set_main_option("sqlalchemy.url", ...)`.
     - Yield + cleanup (`get_settings.cache_clear()`, `_reset_for_tests()` de novo).
   - Helper `_seed(session, *, role, model, cost, ts, error=None, in_tokens=10, out_tokens=20)` que insere `LLMUsageModel(...)` e commita.
   - Casos:
     - `test_stats_default_empty_db_shows_zeros`
     - `test_stats_default_with_data_shows_top_5` (popular 6 roles distintos com custos diferentes; verificar que 5 aparecem na ordem)
     - `test_stats_month_invalid_format_exits_2` (`--month abril`)
     - `test_stats_month_specific_month_isolates_window` (popular linhas em A e B; `--month A` só vê A)
     - `test_stats_by_role_lists_all_roles`
     - `test_stats_by_role_and_by_model_mutually_exclusive`
     - `test_stats_by_model`
     - `test_stats_budget_subcommand_uses_snapshot` — patch `polaris.llm.budget.get_budget_gate` retornando mock cujo `.snapshot()` devolve `BudgetSnapshot(current_spend=Decimal("1.50"), budget=Decimal("5"), month=date(2026,5,1), cache_age_seconds=42)`; verificar `current_spend: 1.5`, `pct_used: 30%`, `cache_age_seconds: 42`.
     - `test_stats_budget_disabled_when_zero` — `LLM_MONTHLY_BUDGET_USD=0`; verificar `pct_used: disabled`.
     - `test_stats_errors_default_limit_20` (popular 25 falhas, contar linhas após header)
     - `test_stats_errors_with_limit_5`
     - `test_stats_errors_invalid_limit_zero_exits_nonzero`
     - `test_stats_errors_invalid_limit_too_high_exits_nonzero`
     - `test_stats_errors_with_month_filter`
     - `test_stats_errors_empty_prints_no_errors`
     - `test_stats_subcommand_does_not_run_migrations` — `monkeypatch.setattr("polaris.db.startup.run_startup_migrations", spy)`; invocar `stats`; `spy.call_count == 0`.

5. Convenções:
   - **Sem hit em LLM** (não há HTTP — sem `respx` necessário).
   - `get_settings.cache_clear()` entre testes.
   - Reset de `BudgetGate` entre testes via `polaris.llm.budget._reset_for_tests`.
   - `LLMUsageModel.timestamp` recebe `datetime.now(timezone.utc)` (não usar `naive`).

6. **Parar após criar testes.** Aguardar aprovação.

---

### Grupo 2 — Implementação (um agente, após aprovação)

**Tarefa:** implementar helpers e CLI até toda a suíte ficar verde.

1. Modificar `polaris/llm/usage_stats.py` adicionando duas funções:

   ```python
   def top_roles_by_cost(aggregated: dict, limit: int = 5) -> list[dict]:
       by_role: dict[str, dict] = aggregated.get("by_role") or {}
       entries = [
           {"role": role, "calls": payload["calls"], "cost": payload["cost"]}
           for role, payload in by_role.items()
       ]
       entries.sort(key=lambda e: (-Decimal(str(e["cost"])), e["role"]))
       return entries[:limit]


   def recent_errors(
       session: Session,
       limit: int = 20,
       reference_month: str | None = None,
   ) -> list[dict]:
       stmt = select(
           LLMUsageModel.timestamp,
           LLMUsageModel.function_role,
           LLMUsageModel.provider,
           LLMUsageModel.model,
           LLMUsageModel.error,
       ).where(LLMUsageModel.error.is_not(None))
       if reference_month is not None:
           month = _parse_month(reference_month)
           end_month = _next_month(month)
           start = datetime(month.year, month.month, 1, tzinfo=timezone.utc)
           end = datetime(end_month.year, end_month.month, 1, tzinfo=timezone.utc)
           stmt = stmt.where(LLMUsageModel.timestamp >= start, LLMUsageModel.timestamp < end)
       stmt = stmt.order_by(LLMUsageModel.timestamp.desc()).limit(limit)
       result: list[dict] = []
       for ts, role, provider, model, error in session.execute(stmt).all():
           msg = error or ""
           if len(msg) > 200:
               msg = msg[:200] + "..."
           prov = provider.value if hasattr(provider, "value") else str(provider)
           ts_str = ts.isoformat() if ts else ""
           result.append(
               {"timestamp": ts_str, "function_role": role, "provider": prov, "model": model, "error": msg}
           )
       return result
   ```

2. Criar `polaris/cli/stats.py`:

   - `stats_app = typer.Typer(no_args_is_help=False, invoke_without_command=True, add_completion=False, help="LLM usage stats and budget state.")`.
   - `@stats_app.callback()` com argumentos `month: str | None = typer.Option(None, "--month", help="YYYY-MM")`, `by_role: bool = typer.Option(False, "--by-role")`, `by_model: bool = typer.Option(False, "--by-model")`, e `ctx: typer.Context`.
   - No callback: `if ctx.invoked_subcommand is not None: return` (deixa sub-comando rodar). Caso contrário roda o sumário/breakdown.
   - Validações (em ordem):
     - `if by_role and by_model: typer.echo("--by-role and --by-model are mutually exclusive", err=True); raise typer.Exit(2)`.
     - Se `month` não-None: tentar parse `YYYY-MM` (regex `^\d{4}-\d{2}$` + verificar `int(year), int(month)`); se falhar `typer.echo("month must be YYYY-MM (e.g. 2026-04)", err=True); raise typer.Exit(2)`.
   - Lógica:
     - `with get_session() as session: aggregated = aggregate_for_month(session, reference_month=month); session.commit()`.
     - Se `by_role`: imprime header `[Roles for {aggregated['reference_month']}]` + linhas; se `aggregated["by_role"] == {}`: `(no calls)`.
     - Se `by_model`: análogo.
     - Caso default: imprime `[Summary]`, `[Budget]`, `[Top 5 roles by cost]`. Snapshot via `get_budget_gate().snapshot()`. `pct_used` = `disabled` se budget == 0 senão `f"{int((current_spend / budget) * 100)}%"`.
   - `@stats_app.command("budget")` para `polaris stats budget` — independente; lê snapshot e imprime sessão `[Budget]`.
   - `@stats_app.command("errors")` para `polaris stats errors --limit N --month YYYY-MM`:
     - `limit: int = typer.Option(20, "--limit", min=1, max=200)` (Typer rejeita fora do range).
     - `month: str | None = typer.Option(None, "--month")` com mesma validação.
     - `with get_session() as session: rows = recent_errors(session, limit=limit, reference_month=month); session.commit()`.
     - Imprime header `[Recent LLM errors (limit={limit})]` + N linhas; sem rows: `(no errors)`.
   - Imports pesados (`from polaris.llm.usage_stats import ...`) **dentro** de cada função, seguindo padrão de `polaris/cli/llm.py`.

3. Modificar `polaris/cli/main.py`:

   ```python
   from polaris.cli.stats import stats_app
   ...
   app.add_typer(stats_app, name="stats")
   ```

   Confirmar que comentário existente "Admin subcommands ... do not run startup migrations" passa a listar `stats` também.

4. Validar:
   - `pytest tests/unit/llm tests/integration/llm tests/integration/cli` passa.
   - `pytest` (suíte completa) passa.
   - `ruff check polaris tests` limpo.
   - Smoke manual no devloop:
     - `polaris stats` em DB recém-migrado mostra `(no calls)` no top-5, zeros no summary, snapshot do budget.
     - Inserir uma linha à mão em `llm_usage` e re-rodar para conferir formatação.

**Convenções obrigatórias:**

- Código em inglês.
- Output da CLI hardcoded em inglês — sem `polaris.i18n`.
- Subcomando `stats` **não** dispara `run_startup_migrations()`.
- Imports de LangChain/respx ausentes — esta feature é DB-only.
- Lazy imports de `polaris.llm.usage_stats` / `polaris.llm.budget` dentro das funções.
- Pydantic v2: nada a usar aqui (não há schema externo). Validação de `--month` por regex local + `_parse_month` reuso.
- Sem `try/except` capturando broad — só validação de fronteira do `--month`.
- Custos formatados via `_fmt_cost` (existente). **Não** introduzir formatador novo.

---

## Condição de Conclusão

- Todos os critérios de aceitação do `spec.md` satisfeitos.
- `pytest` passa.
- `ruff check polaris tests` passa.
- Smoke manual confirma os 6 modos do PRD §7.5.6.5: `stats`, `stats --month`, `stats --by-role`, `stats --by-model`, `stats budget`, `stats errors`.
- Atualizar `.specs/state.md`: setar `67_cli_stats` para `concluida`.
- Registrar em `.specs/notes.md` se algo surpreendente surgir (ex.: limitação do `Decimal` em ordenação, edge case de mês com timezone). Caso contrário, **não escrever**: detalhes locais ficam no `git blame`.
