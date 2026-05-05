# Feature 39 — tools_system

## Objetivo

Entregar o **grupo `system`** de tools — configurações administrativas e telemetria expostas via chat. Cobre mudanças de locale ("muda pra inglês"), consulta da config LLM ativa ("qual modelo tô usando?"), uso/custo do mês ("quanto gastei de LLM esse mês?" — PRD §9.3 explícito em use_cases.md §5), taxas macro do agente Investimentos ("CDI agora é 13" — PRD §6.2.3), e status geral. Espelha funcionalidades já disponíveis na CLI mas via chat.

A feature entrega ~7 tools registradas em `polaris/tools/system.py::get_tools()`. Mesmo padrão das features 34-37 — schemas Pydantic v2 em `polaris/tools/_schemas/system.py`, handlers em `polaris/tools/system.py`, owns_session pattern.

Tools entregues (alinhadas com tools.md §6.6):

| Tool                  | Tipo  | Função                                                                                                                |
| --------------------- | ----- | --------------------------------------------------------------------------------------------------------------------- |
| `get_locale`          | read  | Retorna locale ativo + fonte (`db | env | default`) — espelha `polaris locale show`                                  |
| `set_locale`          | write | Persiste novo locale via `LocaleConfigService.set` — espelha `polaris locale set`. Restrito a `pt-BR` ou `en-US`     |
| `get_llm_config`      | read  | Provider + modelo ativos (sem expor api_key). Espelha `polaris llm show`                                              |
| `get_llm_stats`       | read  | Uso/custo no mês corrente ou específico — espelha `polaris stats`. Sem custo de LLM (puro SQL sobre `llm_usage`)      |
| `get_market_rates`    | read  | Lista taxas macro de `market_rate` (CDI, Selic, inflação, benchmark)                                                  |
| `update_market_rate`  | write | Atualiza chave específica (`cdi_yearly`, etc.) — espelha CLI `polaris market set <key> <value>` (feature 66)         |
| `get_system_status`   | read  | Saúde geral: último alerta disparado, último ciclo mensal de materialização, último debate completed, data atual    |

Decisões deliberadas:

- **`set_locale` permite trocar via chat** (não destrutivo — reversível trivial). Sem `confirm`. Argumento `locale: Literal["pt-BR", "en-US"]`. Persiste em `locale_config` via `LocaleConfigService.set` (feature 42).
- **`get_llm_config` NÃO expõe `api_key`** — schema explícito remove o campo do retorno. Espelha PRD §7.5.6.2 ("`llm show` sem exibir o valor"). Retorno: `{provider, model, key_configured: bool}`.
- **`get_llm_stats` agrega `llm_usage`** — para o mês corrente: total tokens, custo estimado, % do orçamento, top 5 funções mais caras. Args opcionais: `reference_month` (default mês corrente). Retorno alinhado com `polaris stats` da feature 67 (CLI ainda não entregue até esta feature). **Decisão:** esta feature 39 entrega a query SQL inline (não depende de `polaris stats` da feature 67); 67 reaproveita o helper. Helper em `polaris/llm/usage_stats.py` (já existe parcialmente da feature 12 — verificar).
- **`get_market_rates`** lê todos os `market_rate.key`. Cada item: `{key, value, unit, updated_at}`. Sem args.
- **`update_market_rate`** valida `key` contra um set conhecido — `{cdi_yearly, selic_yearly, inflation_yearly, user_benchmark_pct_of_cdi}` (PRD §6.2.3). `value` em float/Decimal. **Importante — dependência cross-block:** state.md cita `39 → 66`. Feature 66 (`market_rate_table_tools`) entrega o bootstrap das taxas e a slice/repositório `polaris/market/`. Esta feature 39 **consome** essa fronteira para expor as taxas no grupo `system`; não recria bootstrap nem CLI de mercado.
- **`get_system_status`** lê 4 sinais:
  - última `alert_history.triggered_at` (mais recente)
  - último ciclo mensal: maior `reference_month` em `fixed_expense_entry`
  - último `debate_session.updated_at` com `status=completed`
  - `now` (datetime + timezone do `Settings`)
  Retorno: `{now, last_alert_triggered_at, last_materialization_month, last_debate_completed_at, timezone}`.
- **Slice `polaris/system/` NÃO criada** — esta feature consome services existentes (`LocaleConfigService` da feature 42, `LLMConfigService` da feature 09, helper de `llm_usage_stats` da feature 12). Tools são contratos finos. Helper `polaris/llm/usage_stats.py::aggregate_for_month(session, reference_month) -> dict` se ainda não existe — criar **mínimo** se necessário.
- **`update_market_rate`** valida via Pydantic Literal. Usa `MarketRateRepository` entregue pela feature 66. Se a API concreta da feature 66 divergir, adaptar esta spec antes de implementar 39; pelo grafo de dependências, 66 já estará concluída.
- **Locale resolvido para serializar mensagens internas** — não há prosa traduzida no retorno destas tools (são quase todas read; `set_locale` retorna confirmação em inglês interno). LLM no Turno 2 traduz pra usuário.
- **`get_llm_stats` budget context** — inclui `{spent_usd, budget_usd, pct_used, days_to_reset}`. Reusa `BudgetGate.snapshot()` da feature 13 (notes.md feature 13 — singleton `_GATE`).
- **`reference_month` validado em formato YYYY-MM** (mesmo validator das features 34/36).

Esta feature **não** entrega: bootstrap de `market_rate` (feature 66), CLI `polaris market set` (feature 66), CLI `polaris stats` (feature 67), CLI `polaris config show` (já existente — feature 16).

Destrava: visibilidade da configuração e custos via chat. Permite ao usuário trocar locale sem CLI. Orquestrador roteia "que modelo de LLM tô usando?" via `route_to_system`.

---

## Referência nos Specs

- CLAUDE.md: "Em `polaris/tools/`: 1 arquivo por grupo"; "Pydantic v2"; "Sem `print`"
- prd.md: [§5.6.4 Localização (i18n)](../../prd.md#564-localização-i18n) — locales suportados; [§6.2.3 Investimentos / Mercado](../../prd.md#623-investimentos--mercado) — taxas macro; [§7.5.2 Env vars](../../prd.md#752-configuração-env-vars); [§7.5.6.2 Configuração do LLM](../../prd.md#7562-configuração-do-llm); [§7.5.6.5 Stats / observabilidade](../../prd.md#7565-stats--observabilidade); [§7.5.9 Controle de orçamento de LLM](../../prd.md#759-controle-de-orçamento-de-llm)
- tools.md: [§6.6 Grupo `system`](../../tools.md#66-grupo-system) — `get_locale/set_locale`, `get_llm_config`, `get_llm_stats`, `get_market_rates`, `update_market_rate`, `get_system_status`, `export_data` (este último fora do MVP)
- schema.md: [`llm_config`](../../schema.md#llm_config), [`llm_usage`](../../schema.md#llm_usage), [`market_rate`](../../schema.md#market_rate), [`alert_history`](../../schema.md#alert_history), [`fixed_expense_entry`](../../schema.md#fixed_expense_entry), [`debate_session`](../../schema.md#debate_session)
- use_cases.md: §5 ("quanto gastei de LLM esse mês?"); §10 ("Toda chamada LLM gera linha em `llm_usage`")

---

## Arquivos Envolvidos

**Status atual (2026-05-04):** `polaris/tools/system.py` **já contém** 2 das 7 tools:
- `get_market_rates` (já implementado, feature 66)
- `update_market_rate` (já implementado, feature 66)

`polaris/tools/_schemas/market.py` (já existe) define `GetMarketRatesInput` e `UpdateMarketRateInput`. Esta feature **adiciona** as 5 tools restantes ao mesmo arquivo `system.py` sem remover/renomear as existentes.

**Modificar:**

- `polaris/tools/system.py`:
  - **Manter** `_get_market_rates`, `_update_market_rate`, `register_group(...)`.
  - **Adicionar** handlers `_get_locale`, `_set_locale`, `_get_llm_config`, `_get_llm_stats`, `_get_system_status`.
  - Estender `_TOOL_DEFS` com as 5 novas tuples `(name, desc, handler, schema)`.

**Criar:**

- `polaris/tools/_schemas/system.py` (novo arquivo, paralelo ao existente `_schemas/market.py`):
  - `class GetLocaleInput(BaseModel)`: (vazio, `extra="forbid"`)
  - `class SetLocaleInput(BaseModel)`: `locale: Literal["pt-BR", "en-US"]`
  - `class GetLlmConfigInput(BaseModel)`: (vazio)
  - `class GetLlmStatsInput(BaseModel)`: `reference_month: str | None = None` (regex `YYYY-MM`)
  - `class GetSystemStatusInput(BaseModel)`: (vazio)
  - **Não** redefinir `GetMarketRatesInput`/`UpdateMarketRateInput` — já vivem em `_schemas/market.py`.
- `polaris/llm/usage_stats.py` (criar **se não existe**):
  - `def aggregate_for_month(session, reference_month: str) -> dict` — agrega `llm_usage` para o mês:
    ```python
    {
        "reference_month": "2026-04",
        "total_input_tokens": int,
        "total_output_tokens": int,
        "total_cost_usd": Decimal,
        "call_count": int,
        "error_count": int,
        "by_role": {"orchestrator": {...}, "transaction_classifier": {...}, ...},
        "by_model": {...},
    }
    ```
- `tests/unit/tools/test_system_schemas.py`
- `tests/unit/llm/test_usage_stats.py` — agregação correta (sem DB, dataset sintético via mock query)
- `tests/integration/llm/test_usage_stats.py`
- `tests/integration/tools/test_tools_system.py`

**Não modificar:**

- Schema do banco — todas as tabelas já existem (feature 03 + 42 + 28)
- `polaris/tools/{expenses,cards,forecasts,alerts,analysis}.py`
- `polaris/i18n/`, `polaris/llm/config_*` — services existentes

---

## Critérios de Aceitação

**Schemas Pydantic**

- [ ] `extra="forbid"` em todos
- [ ] `SetLocaleInput.locale` valida `Literal["pt-BR", "en-US"]`
- [ ] `GetLlmStatsInput.reference_month` formato YYYY-MM ou None
- [ ] `UpdateMarketRateInput.key` valida `Literal[...]` com 4 valores
- [ ] `UpdateMarketRateInput.value > 0`

**Tools — `get_locale`**

- [ ] Retorna `Result.from_ok({"locale": "pt-BR", "source": "db" | "env" | "default"})`
- [ ] DB tem registro → `source: "db"`
- [ ] DB vazio + `Settings.locale != ""` → `source: "env"`
- [ ] DB vazio + env vazia → `source: "default"`, `locale: "pt-BR"`

**Tools — `set_locale`**

- [ ] `set_locale("pt-BR")` persiste; retorna `Result.from_ok({"locale": "pt-BR"})`
- [ ] `set_locale("en-US")` idem
- [ ] `set_locale("fr-FR")` rejeitado por Pydantic
- [ ] Idempotente: `set_locale` no mesmo locale ativo não levanta

**Tools — `get_llm_config`**

- [ ] Retorna `{provider, model, key_configured: bool}`
- [ ] **Nunca** retorna `api_key` no payload
- [ ] DB vazio (LLMConfigService bootstrap) → bootstrap a partir de env, retorna esse

**Tools — `get_llm_stats`**

- [ ] Sem args → mês corrente
- [ ] `reference_month="2026-04"` → mês específico
- [ ] Retorno: `{reference_month, total_input_tokens, total_output_tokens, total_cost_usd, call_count, error_count, by_role: {...}, by_model: {...}, budget: {spent_usd, budget_usd, pct_used}}`
- [ ] Mês sem chamadas → `Result.from_ok({...zeroed...})`
- [ ] `total_cost_usd` em string com 4 casas decimais (`"0.0023"`)
- [ ] `budget` consome `BudgetGate.snapshot()` da feature 13 — consistente com `polaris stats budget`

**Tools — `get_market_rates`**

- [ ] Lista todas as entradas; cada item: `{key, value, unit, updated_at}`
- [ ] DB vazio (estado degenerado, mesmo após feature 66) → `Result.from_ok({"rates": []})`

**Tools — `update_market_rate`**

- [ ] `key` válido, `value > 0` → upsert; retorna `{key, value, updated_at}`
- [ ] `key` inválido → rejeitado por Pydantic
- [ ] `value <= 0` → rejeitado por Pydantic
- [ ] Idempotente: chamar 2x com mesmos valores não duplica
- [ ] `unit` é inferido do `key` (dict literal — `"cdi_yearly" → "%/year"`, `"user_benchmark_pct_of_cdi" → "pct_of_cdi"`, etc.)

**Tools — `get_system_status`**

- [ ] Retorno: `{now, timezone, last_alert_triggered_at, last_materialization_month, last_debate_completed_at}`
- [ ] DB vazio em qualquer fonte → `null` no campo correspondente
- [ ] `now` em ISO8601 com timezone

**Integração com `MarketRateRepository` (feature 66)**

- [ ] `get_market_rates` consome `MarketRateRepository.list_all()` sem acessar `MarketRateModel` direto
- [ ] `update_market_rate` consome `MarketRateRepository.upsert(key, value, unit, updated_at)` e `unit_for_key(key)`; não duplica lógica de unidade nesta feature

**`aggregate_for_month`**

- [ ] Sem chamadas no mês → todos os totais 0
- [ ] Com chamadas → soma correta de tokens, custo, calls
- [ ] Erros (`error != null`) contam em `error_count` mas **continuam** somando em tokens (PRD §7.5.9 esclarece — falhas registram tokens consumidos)
- [ ] `by_role` agrega por `function_role`
- [ ] `by_model` agrega por `model`

**Tests (unit)**

- [ ] `test_set_locale_input_validates_literal`
- [ ] `test_update_market_rate_input_validates_key_literal`
- [ ] `test_update_market_rate_input_rejects_negative_value`
- [ ] `test_aggregate_for_month_sums_tokens`
- [ ] `test_aggregate_for_month_handles_empty`
- [ ] `test_aggregate_for_month_groups_by_role`
- [ ] `test_aggregate_for_month_groups_by_model`

**Tests (integration)**

- [ ] `test_get_locale_db_present`
- [ ] `test_get_locale_db_empty_uses_env`
- [ ] `test_set_locale_persists`
- [ ] `test_get_llm_config_does_not_leak_key`
- [ ] `test_get_llm_stats_current_month`
- [ ] `test_get_llm_stats_specific_month`
- [ ] `test_get_llm_stats_includes_budget`
- [ ] `test_get_market_rates_lists_all`
- [ ] `test_get_market_rates_empty`
- [ ] `test_update_market_rate_creates`
- [ ] `test_update_market_rate_updates_existing`
- [ ] `test_get_system_status_returns_signals`
- [ ] `test_get_system_status_handles_empty_db`

**Convenções**

- [ ] Code em inglês
- [ ] `loguru` em logs; sem `print`
- [ ] Tools owns_session
- [ ] Pydantic v2 em todos os schemas
- [ ] Decimal em monetários
- [ ] Sem migration de schema
- [ ] `get_llm_config` **nunca** expõe api_key — test enforce
- [ ] `pytest` (suíte completa) passa
- [ ] `ruff check polaris tests` passa

---

## Fora do Escopo

- **CLI `polaris market set` e bootstrap de `market_rate`** — feature [`66_market_rate_table_tools`](../66_market_rate_table_tools/spec.md). Esta feature 39 só expõe `get_market_rates` / `update_market_rate` no grupo `system`, delegando à slice `polaris/market/` já entregue por 66.
- **CLI `polaris stats`** — feature [`67_cli_stats`](../67_cli_stats/spec.md). Reaproveita `aggregate_for_month`.
- **`export_data`** — tools.md cita; fora do MVP. Útil mas raro.
- **`set_llm_provider` / `set_llm_model` via chat** — fora; CLI já cobre. Trocar provider impacta auth (api_key); preferimos forçar passagem pela CLI pra garantir prompt interativo de key.
- **`set_llm_key` via chat** — definitivamente fora; chave em chat é vetor de vazamento. CLI usa prompt interativo (PRD §7.5.6.2).
- **Estatísticas mais granulares** (custo por dia, por hora) — `polaris stats` da feature 67 cobre se necessário.
- **Locale per-context** (debate em pt-BR, consulta em en-US) — single-locale MVP.
- **`get_system_status` com saúde detalhada** (tamanho do DB, idade do log, etc.) — fora; orientado a "última atividade" (4 sinais).
- **Atualização de múltiplas taxas em batch** — LLM faz N chamadas se necessário.
- **Tools de debug** (limpar cache do budget gate, force refresh) — feature dedicada se aparecer demanda.
