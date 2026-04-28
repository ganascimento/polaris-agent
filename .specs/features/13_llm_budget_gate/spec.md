# Feature 13 — llm_budget_gate

## Objetivo

Implementar o **gate de orçamento mensal** descrito em [§7.5.9](../../prd.md#759-controle-de-orçamento-de-llm): cap duro `LLM_MONTHLY_BUDGET_USD` (default `5` USD) que **bloqueia novas chamadas LLM antes de saírem pra rede** quando o gasto acumulado do mês corrente excede o teto. Sem este gate, um loop defeituoso de tool-calling ou um debate longo pode estourar a conta sem aviso.

A feature entrega:

1. **Cache em memória do gasto mensal acumulado** com TTL de 1h e detecção de virada de mês — atualização **incremental** após cada call (não invalidação).
2. **Função `check_or_raise()` chamada **antes** de qualquer `invoke()`** — se cache > teto, levanta `BudgetExceededError` (com `current_spend`, `budget`, `reset_date` no payload pra mensagem amigável).
3. **Função `record(cost)`** chamada **após** cada call para atualizar o cache (não invalida).
4. **Refresh incondicional** quando: (a) cold start; (b) TTL > 1h; (c) `current_month != cache.month` (virada de mês detectada). Refresh executa `SELECT SUM(cost_estimate) FROM llm_usage WHERE month = current_month`.
5. **Cabeamento via `BudgetGateCallbackHandler`** (LangChain `BaseCallbackHandler`) anexado em `get_llm` (feature [`10_llm_wrapper_multi_provider`](../10_llm_wrapper_multi_provider/spec.md), modificada novamente). `on_llm_start` chama `check_or_raise`; `on_llm_end` chama `record(cost)` com o custo derivado da [`11_llm_pricing_table`](../11_llm_pricing_table/spec.md).
6. **Comportamento ao exceder**: a exceção propaga ao caller; o orquestrador conversacional (bloco 1.4, ainda não implementado) é responsável por capturar e enviar mensagem amigável ao usuário via Telegram. Nesta feature 13, **a exceção propaga** — operações sem LLM (CLI, jobs determinísticos, leituras de DB) continuam normais por construção (não tocam `get_llm`).
7. **Override `LLM_MONTHLY_BUDGET_USD = 0` desabilita o gate** — pré-call é no-op.

Destrava: feature [`67_cli_stats`](../../state.md) (`polaris stats budget` consulta o cache via `BudgetGate.snapshot()`); feature 39 (`get_llm_stats` tool); fluxo de mensagem amigável quando excede (a ser implementado pelo orchestrator do bloco 1.4).

---

## Referência nos Specs

- CLAUDE.md: "Convenções de código / LLM" — wrapper canônico checa o gate antes; `polaris/llm/` continua como infrastructure adapter
- prd.md: [§7.5.9 Controle de orçamento de LLM](../../prd.md#759-controle-de-orçamento-de-llm) — fonte primária (cache em memória, TTL 1h, atualização incremental, comportamento ao exceder), [§7.5.2](../../prd.md#752-configuração-env-vars) (`LLM_MONTHLY_BUDGET_USD`, `0` desabilita)
- schema.md: [`llm_usage`](../../schema.md#llm_usage) — fonte do `SUM(cost_estimate)` no refresh
- tools.md: — (consumido por `get_llm_stats` em feature 39)
- use_cases.md: §10 (toda chamada LLM gera linha em `llm_usage`; **gate** bloqueia se cache > teto; mensagem amigável; operações sem LLM continuam funcionando; override por env + restart; CI falha se teste tentar chamar LLM real)

---

## Arquivos Envolvidos

**Criar:**

- `polaris/llm/budget.py`:
  - `class BudgetExceededError(Exception)` com atributos `current_spend: Decimal`, `budget: Decimal`, `month: date` (primeiro dia do mês corrente), `reset_date: date` (primeiro dia do próximo mês)
  - `class BudgetGate` com métodos `check_or_raise()`, `record(cost: Decimal)`, `current_spend() -> Decimal`, `snapshot() -> BudgetSnapshot` (dataclass com `current_spend`, `budget`, `month`, `cache_age_seconds`)
  - `dataclass BudgetSnapshot` (frozen) — usado pela feature 67 (CLI stats budget)
  - Função `get_budget_gate() -> BudgetGate` (singleton — `lru_cache` ou instância de módulo) usada pelo callback handler e pela CLI 67
  - `class BudgetGateCallbackHandler(BaseCallbackHandler)` — `on_llm_start` chama `gate.check_or_raise()`; `on_llm_end` chama `gate.record(cost_estimate(...))` usando `metadata` igual ao `UsageCallbackHandler` da feature 12
- `tests/unit/llm/test_budget.py` — unit tests do `BudgetGate` (refresh, increment, raise, month rollover, gate disabled when budget=0). Cache refresh é mockado consultando função interna que recebe a sessão; sem DB real.
- `tests/integration/llm/test_budget_integration.py` — integration test com SQLite efêmero: pré-popular `llm_usage` com várias rows do mês corrente; instanciar `BudgetGate`; chamar `check_or_raise` confirmando refresh e bloqueio
- `tests/integration/llm/test_budget_callback_attached.py` — `get_llm` retorna chat model com `BudgetGateCallbackHandler` anexado (em adição ao `UsageCallbackHandler` da feature 12)

**Modificar:**

- `polaris/llm/factory.py::get_llm` — anexar `BudgetGateCallbackHandler` à lista de callbacks (junto com `UsageCallbackHandler`); preservar metadata existente
- `polaris/llm/__init__.py` — re-exportar `BudgetGate`, `BudgetExceededError`, `BudgetGateCallbackHandler`, `BudgetSnapshot`, `get_budget_gate`

---

## Critérios de Aceitação

**`BudgetExceededError`**

- [ ] Subclasse de `Exception` (não `RuntimeError` — distinção semântica)
- [ ] `__init__(self, *, current_spend: Decimal, budget: Decimal, month: date, reset_date: date) -> None` — kwargs-only
- [ ] `__str__` retorna mensagem em inglês com os 4 valores formatados (consumível pelo orquestrador do bloco 1.4 via `i18n` para tradução; conteúdo aqui é técnico)
- [ ] Atributos acessíveis para o caller construir mensagem amigável: `err.current_spend`, `err.budget`, `err.month`, `err.reset_date`

**`BudgetSnapshot`**

- [ ] `@dataclass(frozen=True) class BudgetSnapshot` com `current_spend: Decimal`, `budget: Decimal`, `month: date`, `cache_age_seconds: int` (>= 0)

**`BudgetGate.check_or_raise`**

- [ ] **Antes** de comparar, chama `_refresh_if_stale()` (cold start / TTL / virada de mês)
- [ ] Lê `Settings.llm_monthly_budget_usd`. Se `Decimal("0")`: retorna sem fazer nada (gate desabilitado)
- [ ] Se `current_spend > budget`: levanta `BudgetExceededError(current_spend=..., budget=..., month=..., reset_date=...)`
- [ ] **Não** compara com `>=` (igualdade ao teto não bloqueia — exatamente no teto deixa passar a próxima call que estourará pelo arredondamento)
- [ ] Determinístico em estado idêntico do cache

**`BudgetGate.record(cost)`**

- [ ] `cost: Decimal >= 0`. Se `< 0`: `ValueError`
- [ ] Atualização **in-place**: `self._spend += cost`. Sem reconsulta ao banco — incremental por design ([§7.5.9](../../prd.md#759-controle-de-orçamento-de-llm))
- [ ] **Não** dispara `check_or_raise` automaticamente — incremento é silencioso. Próxima call dispara o check e bloqueia se necessário (consistente com PRD)
- [ ] Thread-safe? Single-process / single-user, single-writer; sem lock — operação é commutativa entre callbacks (decisão registrada em comentário inline)

**`BudgetGate._refresh_if_stale` e `_refresh_from_db`**

- [ ] `_refresh_if_stale()` decide:
  - Se `self._loaded_at is None`: refresh (cold start)
  - Se `now - self._loaded_at > timedelta(hours=1)`: refresh (TTL)
  - Se `self._month != _current_month()`: refresh (virada de mês)
  - Caso contrário: no-op
- [ ] `_refresh_from_db()` abre `get_session()` própria, executa `select(func.coalesce(func.sum(LLMUsageModel.cost_estimate), 0)).where(LLMUsageModel.timestamp >= start_of_month, LLMUsageModel.timestamp < start_of_next_month)` e popula `self._spend, self._month, self._loaded_at`
- [ ] `start_of_month` = `date(now.year, now.month, 1)` (UTC). `start_of_next_month` calculada similarmente
- [ ] Se sessão falha (DB indisponível): emite `logger.error("budget refresh failed: {}", exc)` e mantém valores antigos (best-effort — não derruba o caller). Se cold start e refresh falha: deixa `_spend = Decimal("0")` e `_loaded_at = now` (gate fica permissivo até próximo refresh; trade-off documentado em comentário inline)

**Singleton `get_budget_gate()`**

- [ ] `get_budget_gate() -> BudgetGate` retorna **mesma instância** para chamadas consecutivas (single-process)
- [ ] Implementado via instância de módulo (`_GATE = BudgetGate()`) ou `functools.lru_cache(maxsize=1)`
- [ ] Em testes: helper para resetar singleton (`get_budget_gate.cache_clear()` se `lru_cache`, ou `polaris.llm.budget._GATE = BudgetGate()` se módulo) — fixture autouse limpa entre testes

**`BudgetGateCallbackHandler`**

- [ ] `__init__(self, gate: BudgetGate | None = None)` — se `None`, usa `get_budget_gate()`. (Permite injeção em testes.)
- [ ] `on_llm_start(serialized, prompts, run_id, metadata=None, **kwargs)`:
  - Lê `metadata.get("function_role", "unknown")` para log de bloqueio
  - Chama `self._gate.check_or_raise()` — se levantar `BudgetExceededError`, **deixa propagar** (o `on_llm_start` da LangChain aborta a chamada se o callback levantar)
  - Antes de levantar, emite `logger.warning("LLM call blocked by budget gate: role={}, spend={}, budget={}", role, spend, budget)`
- [ ] `on_llm_end(response, run_id, metadata=None, **kwargs)`:
  - Lê `provider`/`model` do `metadata` (mesmo schema da feature 12)
  - Lê `input_tokens`/`output_tokens` do `LLMResult` (helper compartilhado com `UsageCallbackHandler` ou duplicado — duplicação é OK pra desacoplar; uma função utilitária em `polaris/llm/_token_extract.py` é aceitável se ambos consumirem)
  - `cost = cost_estimate(provider, model, input_tokens, output_tokens)`
  - `self._gate.record(cost)`
- [ ] `on_llm_error(error, run_id, metadata=None, **kwargs)`:
  - **Não** chama `record` — chamada falha não conta no orçamento (alinhado com PRD: "Pré-call rejeita a chamada antes de sair pra rede — zero token consumido na call que estouraria")
  - **Mas se** a falha veio do próprio gate (`BudgetExceededError`), idem — não conta

**Cabeamento em `get_llm`**

- [ ] `polaris/llm/factory.py::get_llm` anexa **dois** callbacks:
  ```python
  chat = chat.with_config(
      callbacks=[BudgetGateCallbackHandler(), UsageCallbackHandler()],
      ...
  )
  ```
  Ordem importa: `BudgetGate` primeiro (seu `on_llm_start` precisa rodar antes do call propriamente), depois `Usage` (que persiste). LangChain executa callbacks na ordem da lista
- [ ] Cada `get_llm` continua retornando chat model com **uma instância nova** de cada handler — não compartilham estado entre `get_llm` calls (mas o `BudgetGate` em si é singleton via `get_budget_gate()`, então o cache é o mesmo)

**Tests — unit**

- [ ] `test_check_or_raise_no_op_when_budget_zero` — `monkeypatch.setenv("LLM_MONTHLY_BUDGET_USD", "0")`; `gate.check_or_raise()` retorna sem efeito; sink log: zero linhas
- [ ] `test_check_or_raise_passes_when_under_budget` — patchar `_refresh_from_db` para popular `self._spend = Decimal("3")`, budget `5`; `gate.check_or_raise()` não levanta
- [ ] `test_check_or_raise_passes_when_exactly_at_budget` — spend `5`, budget `5`; não levanta (PRD `>` não `>=`)
- [ ] `test_check_or_raise_raises_when_over_budget` — spend `5.01`, budget `5`; `with pytest.raises(BudgetExceededError) as exc_info:`; `exc_info.value.current_spend == Decimal("5.01")`; `exc_info.value.budget == Decimal("5")`; `exc_info.value.month == date.today().replace(day=1)`; `exc_info.value.reset_date == _start_of_next_month()`
- [ ] `test_record_increments_in_place` — `gate._spend = Decimal("3")`; `gate.record(Decimal("0.5"))`; `gate._spend == Decimal("3.5")`
- [ ] `test_record_negative_raises` — `with pytest.raises(ValueError):` `gate.record(Decimal("-0.01"))`
- [ ] `test_record_does_not_call_check` — patchar `gate.check_or_raise = MagicMock()`; `gate.record(...)`; mock não invocado
- [ ] `test_refresh_on_cold_start` — `_loaded_at is None`; patchar `_refresh_from_db` (spy); `gate.check_or_raise()`; spy chamado 1×
- [ ] `test_refresh_on_ttl_expired` — `_loaded_at = now - 2h`; spy; `gate.check_or_raise()`; spy chamado
- [ ] `test_no_refresh_within_ttl` — `_loaded_at = now - 30min`; spy; `gate.check_or_raise()`; spy não chamado
- [ ] `test_refresh_on_month_rollover` — patchar `_current_month` para retornar `date(2026, 5, 1)` enquanto `gate._month == date(2026, 4, 1)`; spy `_refresh_from_db`; `gate.check_or_raise()`; spy chamado; após refresh, `gate._month == date(2026, 5, 1)`
- [ ] `test_refresh_failure_keeps_old_values` — patchar `_refresh_from_db` para `side_effect = OperationalError`; spy log error; chamar `check_or_raise`; valores antigos preservados; log emitido
- [ ] `test_snapshot_returns_frozen_dataclass` — `snap = gate.snapshot()`; `assert isinstance(snap, BudgetSnapshot)`; `with pytest.raises(FrozenInstanceError):` `snap.current_spend = Decimal("999")`

**Tests — integration**

- [ ] `tests/integration/llm/test_budget_integration.py::test_refresh_from_db_sums_current_month` — pré-popular `llm_usage` com 3 linhas do mês corrente (cost `0.10`, `0.20`, `0.30`) + 2 linhas do mês passado (cost `100.00` cada — devem ser ignoradas); session.commit; instanciar `BudgetGate`; `gate._refresh_from_db(session)` ou via `gate.check_or_raise()` patcheando `get_session`; `gate._spend == Decimal("0.60")`
- [ ] `test_refresh_handles_empty_table` — DB sem rows; refresh; `gate._spend == Decimal("0")`
- [ ] `test_check_or_raise_blocks_after_db_populated_over_budget` — pré-popular `llm_usage` com cost total `5.01`; `LLM_MONTHLY_BUDGET_USD=5`; `gate.check_or_raise()` levanta `BudgetExceededError`

**Tests — callback attachment**

- [ ] `tests/integration/llm/test_budget_callback_attached.py::test_get_llm_attaches_budget_gate_callback` — `chat = get_llm("orchestrator")`; inspecionar callbacks; assertir presença de `BudgetGateCallbackHandler` **e** `UsageCallbackHandler` (em ordem: budget primeiro, usage depois)
- [ ] `test_callback_blocks_call_in_on_llm_start` — patchar `_refresh_from_db` para popular spend over budget; instanciar `BudgetGateCallbackHandler`; chamar `handler.on_llm_start(...)`; `with pytest.raises(BudgetExceededError):`
- [ ] `test_callback_records_cost_in_on_llm_end` — patchar `BudgetGate.record` (spy); construir `LLMResult` com tokens 100/50; `handler.on_llm_end(result, ..., metadata={"function_role":"orchestrator","provider":"anthropic","model":"claude-sonnet-4-6"})`; spy chamado 1× com `cost = cost_estimate(ANTHROPIC, "claude-sonnet-4-6", 100, 50)`
- [ ] `test_callback_does_not_record_on_error` — `on_llm_error(...)`; spy `record` não invocado

**Convenções**

- [ ] `pytest tests/unit/llm tests/integration/llm` passa (incluindo todas as features anteriores)
- [ ] `ruff check polaris tests` passa
- [ ] **Sem hit em LLM real**; testes constroem `LLMResult` manualmente
- [ ] `BudgetGate` é thread-unsafe por design — single-process / single-user; comentário inline registra
- [ ] Singleton resetado em fixture autouse para isolamento de testes

---

## Fora do Escopo

- **Mensagem amigável ao usuário no Telegram** ao bloquear — bloco 1.4 (`33_tool_loader_dispatcher`) vai capturar `BudgetExceededError` no orchestrator e formatar via i18n. Esta feature 13 só **levanta** a exceção; o caller decide UX.
- **CLI `polaris stats budget`** — feature [`67_cli_stats`](../../state.md). Consome `BudgetGate.snapshot()` (criado aqui).
- **Tool `get_llm_stats`** — feature [`39_tools_system`](../../state.md).
- **Persistência do cache em DB** — explicitamente fora; PRD diz "single-writer + single-process, cache in-memory é suficiente".
- **Override do orçamento via CLI** — fora; PRD: "Override: ajustar `LLM_MONTHLY_BUDGET_USD` requer restart do container — é env var de bootstrap, sem CLI".
- **Alert de "perto do teto"** (ex.: 80%) — fora do MVP. Pode virar alert do catálogo §5.4.2 no futuro.
- **Cap por modelo** ou cap por role — explicitamente fora; cap único é `LLM_MONTHLY_BUDGET_USD`.
- **Decay / sliding window** — janela é mês civil (1º ao último dia); virada de mês reseta.
- **Async-real (`AsyncBudgetGate`)** — `BaseCallbackHandler` cobre sync e async; lock se async-paralelo virar problema, mas single-user single-process minimiza.
- **Event de "budget exceeded" para alert proativo** — fora do MVP; o caller (orchestrator do bloco 1.4) lida com a exceção pontualmente.
