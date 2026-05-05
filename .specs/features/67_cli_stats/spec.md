# Feature 67 — cli_stats

## Objetivo

Implementar o subcomando administrativo `polaris stats` ([§7.5.6.5](../../prd.md#7565-stats--observabilidade)) — view agregada da tabela [`llm_usage`](../../schema.md#llm_usage) e do gate de orçamento ([§7.5.9](../../prd.md#759-controle-de-orçamento-de-llm)). É **CLI-only**, **read-only**, **sem chamada de LLM**: tudo é SQL local em cima da `llm_usage` que as features 12/13 já populam.

A feature entrega:

1. Novo `polaris/cli/stats.py` com `stats_app = typer.Typer(...)` e 3 sub-comandos + 2 flags do default:
   - `polaris stats` — sumário do mês corrente (total de tokens, custo, orçamento consumido vs. teto, **top 5 `function_role` mais caros**).
   - `polaris stats --month YYYY-MM` — mesmo sumário pra um mês específico.
   - `polaris stats --by-role` — breakdown por `function_role`.
   - `polaris stats --by-model` — breakdown por `model`.
   - `polaris stats budget` — estado do gate de orçamento ([§7.5.9](../../prd.md#759-controle-de-orçamento-de-llm)) — gasto/teto/% e idade do cache.
   - `polaris stats errors` — últimas chamadas com `error` preenchido.
2. Helper interno em `polaris/llm/usage_stats.py` para suportar **top-N por role** (top 5 por padrão) e **lista de erros recentes** — ambos encapsulados na camada `llm/usage_stats.py`, não no CLI (CLI só formata).
3. Registro no `polaris/cli/main.py` (`app.add_typer(stats_app, name="stats")`) seguindo o padrão "subcomando administrativo **não** dispara `run_startup_migrations()`" da feature 15.

A feature **não cria tabela nova**, **não muda schema**, **não chama LLM**. Toda agregação é `SELECT ... FROM llm_usage WHERE timestamp ∈ [start_of_month, start_of_next_month)`.

Destrava: use case §9 (administração via CLI) e §10 (observabilidade & controle de custo) — operador consegue auditar gasto, identificar regressões, decidir antes do gate bloquear.

---

## Referência nos Specs

- CLAUDE.md:
  - "Camadas — controller / service / domain / repository" — CLI subcomando é controller; lê via service/módulo `llm/usage_stats.py`.
  - "Convenções de código / Estilo" — output da CLI **hardcoded em inglês** (não traduzir; [§5.6.4](../../prd.md#564-localização-i18n)).
  - "Convenções de código / Defensive programming" — não validar cenários impossíveis; só validar fronteira (input do `--month`).
  - "Convenções de código / Estilo / Sem comentários explicando o óbvio".
- prd.md:
  - [§7.5.6.5 Stats / observabilidade](../../prd.md#7565-stats--observabilidade) — comandos canônicos
  - [§7.5.9 Controle de orçamento de LLM](../../prd.md#759-controle-de-orçamento-de-llm) — `BudgetGate.snapshot()` consumido em `stats budget`
  - [§7.5.6 CLI de administração](../../prd.md#756-cli-de-administração) — convenções gerais (precedência, gating de migrations)
- schema.md:
  - [`llm_usage`](../../schema.md#llm_usage) — fonte canônica das colunas usadas (`timestamp`, `function_role`, `model`, `input_tokens`, `output_tokens`, `cost_estimate`, `error`)
- tools.md:
  - `get_llm_stats` (read) é a tool LLM equivalente (feature 39); ambas devem produzir números **consistentes** porque ambas chamam `aggregate_for_month`.
- use_cases.md: §9 (`polaris stats ...`), §10 (cache/gate de orçamento, observabilidade)

---

## Arquivos Envolvidos

**Criar:**

- `polaris/cli/stats.py` — `stats_app: typer.Typer` com 1 callback default (sumário) + 3 sub-comandos (`budget`, `errors`) e flags `--month`, `--by-role`, `--by-model`.
- `tests/integration/cli/test_cli_stats.py` — invocação dos sub-comandos via `CliRunner`.
- `tests/unit/llm/test_usage_stats_top_roles.py` — helper de top-N puro (input dict → output list).
- `tests/integration/llm/test_usage_stats_errors.py` — helper `recent_errors` contra DB efêmero.

**Modificar:**

- `polaris/llm/usage_stats.py` — acrescentar:
  - `top_roles_by_cost(aggregated: dict, limit: int = 5) -> list[dict]` — função pura sobre o dict retornado por `aggregate_for_month`; ordena `by_role` por custo desc, limita.
  - `recent_errors(session, limit: int = 20) -> list[dict]` — `select(LLMUsageModel).where(error is not None).order_by(timestamp desc).limit(limit)`; retorna lista de dicts com `timestamp`, `function_role`, `provider`, `model`, `error` (truncado a 200 chars).
- `polaris/cli/main.py` — `from polaris.cli.stats import stats_app; app.add_typer(stats_app, name="stats")`. Não dispara `run_startup_migrations()`.

---

## Critérios de Aceitação

**Sub-app e registro**

- [ ] `polaris/cli/stats.py` define `stats_app = typer.Typer(no_args_is_help=False, invoke_without_command=True, add_completion=False, help="...")`. `invoke_without_command=True` é necessário pra `polaris stats` (sem sub) ser válido.
- [ ] Registrado em `polaris/cli/main.py` via `app.add_typer(stats_app, name="stats")` — após os outros admin sub-apps.
- [ ] `polaris stats --help` lista os sub-comandos (`budget`, `errors`) e as flags (`--month`, `--by-role`, `--by-model`).
- [ ] `polaris stats` (sem argumentos) **não** dispara `run_startup_migrations()` — verificável via spy patch em `polaris.db.startup.run_startup_migrations`.
- [ ] Output em **inglês**, hardcoded ([§5.6.4](../../prd.md#564-localização-i18n)).

**`polaris stats` (default) — sumário**

- [ ] Default callback abre `get_session()`, chama `aggregate_for_month(session, reference_month=None)` (= mês corrente UTC), calcula top-5 roles por custo via `top_roles_by_cost(aggregated, limit=5)`.
- [ ] Lê `BudgetGate.snapshot()` (não chama `check_or_raise`) para mostrar `monthly_budget_usd`, `current_spend`, `% used` e `cache_age_seconds`.
- [ ] Output formatado com seções `[Summary]`, `[Budget]`, `[Top 5 roles by cost]`, separadas por linha em branco. Cada linha de top-5 é `<rank>. <role>  calls=<n>  cost_usd=<x>`.
- [ ] Quando o mês não tem chamadas: `[Summary]` mostra zeros, `[Top 5 roles by cost]` imprime `(no calls)`. Exit 0.
- [ ] Quando `LLM_MONTHLY_BUDGET_USD=0` (gate desabilitado): `[Budget]` mostra `disabled` em vez de `% used`.
- [ ] Custos formatados via `_fmt_cost` existente em `polaris/llm/usage_stats.py` (sem trailing zeros, sem notação científica).

**`polaris stats --month YYYY-MM`**

- [ ] Aceita `YYYY-MM` (ex.: `2026-04`); formato inválido → `typer.Exit(code=2)` com mensagem em stderr `month must be YYYY-MM (e.g. 2026-04)`. Validação local antes de tocar DB.
- [ ] Para um mês válido sem chamadas, mostra zeros (não erra).
- [ ] **`--month` é incompatível com `--by-role`/`--by-model`?** Não — pode combinar. `--month 2026-04 --by-role` usa o mês especificado pra breakdown.
- [ ] Quando combinado com flag de breakdown, ainda reporta `reference_month` antes do breakdown.

**`polaris stats --by-role`**

- [ ] Lista todas as entradas de `aggregated["by_role"]` ordenadas por custo desc.
- [ ] Cada linha: `<role>  calls=<n>  cost_usd=<x>`. Header `[Roles for <YYYY-MM>]` antes da lista.
- [ ] Sem chamadas no mês → `(no calls)`.
- [ ] Mutuamente exclusivo com `--by-model`: passar ambos ⇒ `typer.Exit(code=2)` com mensagem `--by-role and --by-model are mutually exclusive`.

**`polaris stats --by-model`**

- [ ] Mesma forma de `--by-role`, sobre `aggregated["by_model"]`. Header `[Models for <YYYY-MM>]`.
- [ ] Mutuamente exclusivo com `--by-role` (mesma checagem do critério acima).

**`polaris stats budget`**

- [ ] Sub-comando dedicado (`@stats_app.command("budget")`).
- [ ] Lê `BudgetGate.snapshot()`. Output:
  ```
  [Budget]
  month: YYYY-MM
  monthly_budget_usd: <budget>
  current_spend: <spend>
  pct_used: <p>%   (or "disabled" when budget == 0)
  cache_age_seconds: <s>
  ```
- [ ] Quando budget == 0 (`disabled`), `pct_used` lê `disabled` literal.
- [ ] Sem `--month` (estado é runtime do cache; histórico cobre o `stats --month YYYY-MM`).

**`polaris stats errors`**

- [ ] Sub-comando `@stats_app.command("errors")`.
- [ ] Aceita opção `--limit INT` (default 20, `ge=1, le=200`); valores fora do range → Typer rejeita com exit != 0.
- [ ] Aceita opção `--month YYYY-MM` opcional; default = sem filtro de mês (últimas N falhas globais).
- [ ] Implementa via novo helper `recent_errors(session, limit, reference_month=None)` em `polaris/llm/usage_stats.py`.
- [ ] Output: header `[Recent LLM errors (limit=<n>)]` + N linhas no formato `<isoformat timestamp>  role=<role>  provider=<p>  model=<m>  error="<msg truncado a 200 chars>"`.
- [ ] Sem erros: `(no errors)`. Exit 0 — vazio **não** é falha.

**Helpers em `polaris/llm/usage_stats.py`**

- [ ] `top_roles_by_cost(aggregated: dict, limit: int = 5) -> list[dict]` — pura, sem DB. Recebe o dict retornado por `aggregate_for_month`. Ordena `aggregated["by_role"].items()` por `Decimal(item["cost"])` desc. Empate ordenado por nome do role (estável). Retorna `list[{"role": str, "calls": int, "cost": str}]` truncada por `limit`.
- [ ] `top_roles_by_cost` lida com `aggregated["by_role"] == {}` retornando `[]`.
- [ ] `recent_errors(session: Session, limit: int = 20, reference_month: str | None = None) -> list[dict]`:
  - `select(LLMUsageModel.timestamp, function_role, provider, model, error).where(error.is_not(None))` + filtro de janela de mês quando `reference_month` é dado (reusa `_parse_month`/`_next_month`); `order_by(timestamp.desc()).limit(limit)`.
  - Retorna `list[dict]` com `timestamp` em ISO 8601 UTC, `error` truncado em 200 chars (sufixo `...` quando truncado), `provider` como `.value` quando enum.

**Tests — unit**

- [ ] `test_top_roles_by_cost_returns_top_n_sorted_desc` — input com 7 roles; limit=3; resultado tem 3 elementos ordenados por custo desc.
- [ ] `test_top_roles_by_cost_handles_empty_dict` — `top_roles_by_cost({"by_role": {}})` → `[]`.
- [ ] `test_top_roles_by_cost_tiebreak_by_name` — dois roles com mesmo custo; ordem do retorno é alfabética (estável).
- [ ] `test_top_roles_by_cost_decimal_safety` — custos como string `"0.000123"` são comparados como `Decimal`, não lex.

**Tests — integration**

- [ ] `tests/integration/llm/test_usage_stats_errors.py::test_recent_errors_returns_only_failures` — popular `llm_usage` com 3 sucessos + 2 falhas; `recent_errors(session)` retorna 2.
- [ ] `test_recent_errors_orders_desc_by_timestamp` — falhas em t1 e t2 (t2 > t1); resultado começa em t2.
- [ ] `test_recent_errors_truncates_long_error_msg` — erro de 500 chars; resultado tem 200 chars + `...`.
- [ ] `test_recent_errors_filters_by_month` — falha em mês A e mês B; `reference_month` aponta pra A; resultado só tem A.
- [ ] `test_recent_errors_empty_returns_empty_list` — DB vazio → `[]`.

**Tests — CLI**

- [ ] Fixture `_cli_db(tmp_path, monkeypatch)` igual ao padrão da feature 15: `DATA_DIR=tmp_path`, env `TELEGRAM_BOT_TOKEN`/`LLM_API_KEY` falsos, `get_settings.cache_clear()`, `alembic upgrade head` apontando para `tmp_path/polaris.sqlite`, `_reset_for_tests()` do budget gate.
- [ ] `test_stats_default_empty_db_shows_zeros` — `runner.invoke(app, ["stats"])`; exit 0; output contém `[Summary]`, `total_input_tokens: 0`, `[Top 5 roles by cost]`, `(no calls)`.
- [ ] `test_stats_default_with_data_shows_top_5` — pre-popula 6 roles via `session.add(LLMUsageModel(...))` (timestamps no mês atual); invoca `stats`; output mostra exatamente 5 roles ordenados por custo desc.
- [ ] `test_stats_month_invalid_format_exits_2` — `runner.invoke(app, ["stats", "--month", "abril"])`; exit 2; stderr contém `must be YYYY-MM`.
- [ ] `test_stats_month_specific_month_isolates_window` — popular linhas em mês A e mês B; `--month <A>` só vê A.
- [ ] `test_stats_by_role_lists_all_roles` — popular 4 roles distintos; `stats --by-role` lista 4 linhas (sem corte).
- [ ] `test_stats_by_role_and_by_model_mutually_exclusive` — `stats --by-role --by-model` → exit 2 + mensagem.
- [ ] `test_stats_by_model` — análogo a by_role, com 3 modelos.
- [ ] `test_stats_budget_subcommand_uses_snapshot` — patch em `BudgetGate.snapshot` retornando `BudgetSnapshot(current_spend=Decimal("1.50"), budget=Decimal("5"), month=date(...), cache_age_seconds=42)`; output contém `current_spend: 1.5`, `pct_used: 30%`, `cache_age_seconds: 42`.
- [ ] `test_stats_budget_disabled_when_zero` — `LLM_MONTHLY_BUDGET_USD=0` env; output contém `pct_used: disabled`.
- [ ] `test_stats_errors_default_limit_20` — popular 25 falhas; `runner.invoke(app, ["stats", "errors"])`; output tem 20 linhas (após o header).
- [ ] `test_stats_errors_with_limit_5` — `stats errors --limit 5`; 5 linhas.
- [ ] `test_stats_errors_invalid_limit_exits_nonzero` — `stats errors --limit 0` → exit != 0; `--limit 999` → exit != 0.
- [ ] `test_stats_errors_with_month_filter` — falhas em A e B; `stats errors --month <A>` só A.
- [ ] `test_stats_errors_empty_prints_no_errors` — DB vazio; output contém `(no errors)`.
- [ ] `test_stats_subcommand_does_not_run_migrations` — patch spy em `polaris.db.startup.run_startup_migrations`; invocar `stats`; spy `call_count == 0`.

**Convenções**

- [ ] `pytest tests/unit/llm tests/integration/llm tests/integration/cli` passa.
- [ ] `ruff check polaris tests` passa.
- [ ] **Sem chamada de LLM** (não usa `respx` porque não há HTTP — `llm/usage_stats.py` é puramente DB).
- [ ] CLI **não** dispara `run_startup_migrations()` (subcomando administrativo).
- [ ] Imports pesados (LangChain etc.) ficam dentro das funções de comando, não no top do módulo — segue padrão de `polaris/cli/llm.py`.
- [ ] Output da CLI hardcoded em inglês; nenhuma string de output usa `polaris.i18n.translate`.
- [ ] Tabela `llm_usage` é a **única** fonte de verdade — não inventar tabela/cache derivado.

---

## Fora do Escopo

- **`polaris stats export <csv|json>`** — fora; output é texto plano. Quando aparecer demanda real, fácil de adicionar.
- **Filtros adicionais** (por provider, por dia, por intervalo arbitrário) — fora; PRD §7.5.6.5 lista só os 6 modos. `--month YYYY-MM` é a granularidade temporal canônica.
- **Comparação MoM** (% delta vs. mês anterior) — fora; histórico vive no DB, operador compara olhando dois meses sequenciais.
- **`stats --watch`** (auto-refresh) — fora; modo interativo é responsabilidade do `lnav` em logs (feature 68), não do `stats`.
- **Stats de jobs determinísticos** (alertas, scheduler) — fora; `llm_usage` cobre só LLM. Métricas de job não são o foco do PRD §7.5.6.5.
- **Truncamento configurável de erro** — fora; 200 chars hardcoded é suficiente. Se erro completo for necessário, operador consulta `lnav` direto na `polaris.log` (feature 68) ou SQL no `llm_usage`.
- **Tool LLM `get_llm_stats`** — coberta pela feature 39 (`tools_system`). Esta feature reusa o mesmo helper (`aggregate_for_month`); consistência vem de chamarem o mesmo código.
- **Stats por intervalo cross-mês** (`--from / --to`) — fora; PRD prescreve granularidade mensal.
- **Cache de stats** — fora; agregações são SELECTs simples sobre tabela tiny indexada por `(month_iso, function_role)`. SQLite resolve em ms.
