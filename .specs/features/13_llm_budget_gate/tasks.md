# Tasks — Feature 13: llm_budget_gate

## Antes de Começar

Leia antes de escrever qualquer linha:

- `.specs/features/13_llm_budget_gate/spec.md`
- `CLAUDE.md`:
  - "Convenções de código / LLM" — wrapper canônico checa o gate antes
  - "DDD incremental" — `polaris/llm/` é infrastructure adapter; `BudgetGate` é singleton de processo, não entidade DDD
  - "Notas práticas DDD / Transação / Unit of Work" — refresh do gate abre sessão própria (boundary)
- `.specs/prd.md` [§7.5.9 Controle de orçamento de LLM](../../prd.md#759-controle-de-orçamento-de-llm) — fonte primária. Ler atentamente:
  - Cache em memória, **atualização incremental** (não invalidação)
  - TTL **1h** = rede de segurança
  - Refresh força quando `current_month != cache.month`
  - Pré-call rejeita antes de sair pra rede — zero token consumido
  - Mensagem ao usuário via Telegram = responsabilidade do orquestrador (bloco 1.4); aqui só propaga exceção
  - `LLM_MONTHLY_BUDGET_USD=0` desabilita
- `polaris/db/models/llm_usage.py` (feature 03) — `cost_estimate: Numeric(14, 6)`
- `polaris/llm/factory.py` (features 10/12) — `get_llm` que será modificado novamente
- `polaris/llm/usage_callback.py` (feature 12) — entender `_extract_tokens` (helper pode ser refatorado para módulo compartilhado)
- `polaris/llm/pricing.py` (feature 11) — `cost_estimate` consumido aqui
- `polaris/config/settings.py` (feature 01) — `Settings.llm_monthly_budget_usd: Decimal`
- `.specs/state.md` — confirma deps `12`

Não ler:

- Specs 14, 15, 16, 17 — independentes desta.
- Specs do bloco 1.4 (orchestrator) — vai capturar `BudgetExceededError` mas trabalho é deles.

---

## Plano de Execução

TDD aplica. Comportamento determinístico em todos os ramos. Sem paralelismo — escopo coeso, callbacks dependentes do `BudgetGate`. Três grupos sequenciais:

- **Grupo 1 — testes** (sequencial, **pausa para aprovação**): `tests/unit/llm/test_budget.py` + `tests/integration/llm/test_budget_integration.py` + `tests/integration/llm/test_budget_callback_attached.py`. Pausa.
- **Grupo 2 — implementação** (após aprovação): `polaris/llm/budget.py` (gate + exceção + snapshot + callback handler) + modificação em `polaris/llm/factory.py` + re-export em `__init__.py`. Eventualmente extrair helper `_extract_tokens` compartilhado entre `usage_callback.py` e `budget.py`.
- **Grupo 3 — refatoração leve** (opcional, mesmo PR): mover `_extract_tokens` para `polaris/llm/_token_extract.py` e reusar nos dois callbacks; manter testes verdes.

---

### Grupo 1 — Testes (um agente)

**Tarefa:** escrever os 3 arquivos de teste — sem implementar.

1. `tests/unit/llm/test_budget.py`:
   - Imports: `Decimal`, `date`, `datetime`, `timedelta`, `MagicMock`, `pytest`. Importar `BudgetGate`, `BudgetExceededError`, `BudgetSnapshot`, `get_budget_gate` de `polaris.llm.budget`.
   - Fixture autouse `_reset_singleton`: chama `polaris.llm.budget._reset_for_tests()` (helper interno) ou recria a instância antes/depois de cada teste.
   - Fixture autouse `_clear_settings_cache`: `get_settings.cache_clear()` antes/depois.

   Casos:
   - `test_check_or_raise_no_op_when_budget_zero` — `monkeypatch.setenv("LLM_MONTHLY_BUDGET_USD", "0")`; sink log; gate = BudgetGate(); `gate.check_or_raise()`; sem log, sem raise.
   - `test_check_or_raise_passes_when_under_budget` — patchar `gate._refresh_from_db` (monkeypatch.setattr) para popular `gate._spend = Decimal("3"); gate._month = date(...); gate._loaded_at = datetime.now(UTC)`; budget=5 (default); `gate.check_or_raise()` não levanta.
   - `test_check_or_raise_passes_when_exactly_at_budget` — spend=5, budget=5; não levanta.
   - `test_check_or_raise_raises_when_over_budget` — spend=5.01, budget=5; `with pytest.raises(BudgetExceededError) as exc:`; verificar atributos de `exc.value`.
   - `test_record_increments_in_place` — gate inicializado com spend=3; `gate.record(Decimal("0.5"))`; spend=3.5.
   - `test_record_zero_no_op` — `gate.record(Decimal("0"))`; spend inalterado.
   - `test_record_negative_raises` — `with pytest.raises(ValueError, match="non-negative"):`.
   - `test_record_does_not_call_check` — patchar `gate.check_or_raise = MagicMock()`; `gate.record(Decimal("100"))`; mock.call_count == 0.
   - `test_refresh_on_cold_start` — gate fresh (loaded_at=None); spy em `gate._refresh_from_db`; `gate.check_or_raise()`; spy chamado 1×.
   - `test_refresh_on_ttl_expired` — `gate._loaded_at = datetime.now(UTC) - timedelta(hours=2); gate._spend = Decimal("3"); gate._month = date(...)`; spy refresh; check; spy chamado.
   - `test_no_refresh_within_ttl` — `_loaded_at = now - 30min`; spy; check; spy NÃO chamado.
   - `test_refresh_on_month_rollover` — `gate._month = date(2026,4,1)`; patchar `polaris.llm.budget._current_month` para retornar `date(2026,5,1)`; spy refresh; check; spy chamado; após, `gate._month == date(2026,5,1)`.
   - `test_refresh_failure_keeps_old_values` — patchar `_refresh_from_db` para `side_effect=Exception("boom")`; spy log error; pré-popular spend=3, loaded_at antigo; chamar check; spend ainda 3; loaded_at não atualizado; log captura `ERROR "budget refresh failed"`.
   - `test_refresh_failure_cold_start_permissive` — gate fresh; refresh raises; check NÃO levanta `BudgetExceededError`; spend=0, loaded_at=now (gate permissivo até próximo refresh).
   - `test_snapshot_returns_frozen` — `snap = gate.snapshot()`; `assert isinstance(snap, BudgetSnapshot)`; `with pytest.raises(dataclasses.FrozenInstanceError):` `snap.current_spend = Decimal("999")`.
   - `test_get_budget_gate_singleton` — `gate1 = get_budget_gate(); gate2 = get_budget_gate()`; `assert gate1 is gate2`.
   - `test_callback_on_llm_start_calls_check_or_raise` — patchar `BudgetGate.check_or_raise = MagicMock()`; handler.on_llm_start(...); mock chamado 1×.
   - `test_callback_on_llm_start_raises_when_over_budget` — spy log warning; configurar gate over budget; `with pytest.raises(BudgetExceededError):` handler.on_llm_start(...).
   - `test_callback_on_llm_end_calls_record_with_cost_estimate` — patchar `gate.record = MagicMock()`; patchar `polaris.llm.budget.cost_estimate` retornando `Decimal("0.5")`; handler.on_llm_end(LLMResult(..., llm_output={"token_usage":{"prompt_tokens":100,"completion_tokens":50}}), metadata={"function_role":"orchestrator","provider":"anthropic","model":"claude-sonnet-4-6"}); record.call_args == ((Decimal("0.5"),),).
   - `test_callback_on_llm_error_does_not_record` — handler.on_llm_error(RuntimeError("x"), ...); record.call_count == 0.

2. `tests/integration/llm/test_budget_integration.py`:
   - Fixture `integration_db_session`. Helper `_create_usage_row(session, *, cost, when)` que constrói `LLMUsageModel` e `session.add` + flush.
   - Helper `_set_loaded_state(gate, spend, month, loaded_at)` para preparar gate.
   - `test_refresh_from_db_sums_current_month` — pré-popular 3 rows do mês corrente (cost 0.10, 0.20, 0.30) + 2 do mês passado (cost 100.00 cada); commit; gate = BudgetGate(); patchar `polaris.llm.budget.get_session` para retornar context manager apontando para integration session; chamar `gate._refresh_if_stale()`; `gate._spend == Decimal("0.60")`.
   - `test_refresh_empty_table` — DB vazio; refresh; spend=0.
   - `test_check_or_raise_blocks_after_db_over_budget` — pré-popular cost total 5.01; `monkeypatch.setenv("LLM_MONTHLY_BUDGET_USD","5")`; `with pytest.raises(BudgetExceededError):` gate.check_or_raise().

3. `tests/integration/llm/test_budget_callback_attached.py`:
   - Pré-popular config válida.
   - `test_get_llm_attaches_both_callbacks_in_order` — chat = get_llm("orch", session=session); inspecionar callbacks; assertir lista `[BudgetGateCallbackHandler, UsageCallbackHandler]` em ordem (budget primeiro). Comparar `type(...)` para tolerar instâncias distintas.
   - `test_get_llm_each_call_creates_new_callback_instances` — 2× get_llm; `id(chat_a.callbacks[0]) != id(chat_b.callbacks[0])`.
   - `test_get_llm_metadata_unchanged_by_budget_addition` — `chat.metadata["function_role"] == "orch"`, `chat.metadata["provider"]`, `chat.metadata["model"]` continuam preservados.

4. Convenções:
   - Sink loguru via fixture autouse para captura.
   - `respx` strict mode (já default em conftest).
   - Reset singleton entre testes — sem isso, tests influenciam um ao outro.
   - Mock do cost_estimate só onde necessário (testes do callback); testes do gate mockam `_refresh_from_db` direto.

5. **Parar após criar testes.** Aguardar aprovação.

---

### Grupo 2 — Implementação (um agente, após aprovação)

**Tarefa:** implementar `polaris/llm/budget.py`, modificar `polaris/llm/factory.py` e atualizar `__init__.py`.

1. `polaris/llm/budget.py`:
   ```python
   from __future__ import annotations

   from dataclasses import dataclass
   from datetime import date, datetime, timedelta, timezone
   from decimal import Decimal
   from typing import Any
   from uuid import UUID

   from langchain_core.callbacks import BaseCallbackHandler
   from langchain_core.outputs import LLMResult
   from loguru import logger
   from sqlalchemy import func, select

   from polaris.config import get_settings
   from polaris.db.engine import get_session
   from polaris.db.enums import LLMProvider
   from polaris.db.models.llm_usage import LLMUsageModel
   from polaris.llm.pricing import cost_estimate

   _TTL = timedelta(hours=1)


   class BudgetExceededError(Exception):
       def __init__(
           self,
           *,
           current_spend: Decimal,
           budget: Decimal,
           month: date,
           reset_date: date,
       ) -> None:
           super().__init__(
               f"LLM monthly budget exceeded: spend={current_spend} > budget={budget} "
               f"(month={month.isoformat()}, resets={reset_date.isoformat()})"
           )
           self.current_spend = current_spend
           self.budget = budget
           self.month = month
           self.reset_date = reset_date


   @dataclass(frozen=True)
   class BudgetSnapshot:
       current_spend: Decimal
       budget: Decimal
       month: date
       cache_age_seconds: int


   def _current_month() -> date:
       now = datetime.now(timezone.utc).date()
       return now.replace(day=1)


   def _start_of_next_month(month: date) -> date:
       if month.month == 12:
           return date(month.year + 1, 1, 1)
       return date(month.year, month.month + 1, 1)


   class BudgetGate:
       def __init__(self) -> None:
           self._spend: Decimal = Decimal("0")
           self._month: date | None = None
           self._loaded_at: datetime | None = None

       def check_or_raise(self) -> None:
           settings = get_settings()
           budget = Decimal(settings.llm_monthly_budget_usd)
           if budget == Decimal("0"):
               return
           self._refresh_if_stale()
           if self._spend > budget:
               month = self._month or _current_month()
               raise BudgetExceededError(
                   current_spend=self._spend,
                   budget=budget,
                   month=month,
                   reset_date=_start_of_next_month(month),
               )

       def record(self, cost: Decimal) -> None:
           if cost < Decimal("0"):
               raise ValueError("cost must be non-negative")
           # Single-process / single-user: incremento sem lock.
           self._spend += cost

       def current_spend(self) -> Decimal:
           return self._spend

       def snapshot(self) -> BudgetSnapshot:
           settings = get_settings()
           age = (
               int((datetime.now(timezone.utc) - self._loaded_at).total_seconds())
               if self._loaded_at
               else 0
           )
           return BudgetSnapshot(
               current_spend=self._spend,
               budget=Decimal(settings.llm_monthly_budget_usd),
               month=self._month or _current_month(),
               cache_age_seconds=age,
           )

       def _refresh_if_stale(self) -> None:
           now = datetime.now(timezone.utc)
           if self._loaded_at is None:
               self._refresh_from_db(now)
               return
           if now - self._loaded_at > _TTL:
               self._refresh_from_db(now)
               return
           if self._month != _current_month():
               self._refresh_from_db(now)

       def _refresh_from_db(self, now: datetime) -> None:
           month = _current_month()
           start = datetime(month.year, month.month, 1, tzinfo=timezone.utc)
           end_month = _start_of_next_month(month)
           end = datetime(end_month.year, end_month.month, 1, tzinfo=timezone.utc)
           try:
               with get_session() as session:
                   total = session.execute(
                       select(func.coalesce(func.sum(LLMUsageModel.cost_estimate), 0))
                       .where(LLMUsageModel.timestamp >= start)
                       .where(LLMUsageModel.timestamp < end)
                   ).scalar_one()
                   self._spend = Decimal(total)
                   self._month = month
                   self._loaded_at = now
           except Exception as exc:  # noqa: BLE001 — observability falha gracefully
               logger.error("budget refresh failed: {}", exc)
               # Cold start fallback: gate permissivo até próximo refresh.
               if self._month is None:
                   self._spend = Decimal("0")
                   self._month = month
                   self._loaded_at = now


   _GATE: BudgetGate | None = None


   def get_budget_gate() -> BudgetGate:
       global _GATE
       if _GATE is None:
           _GATE = BudgetGate()
       return _GATE


   def _reset_for_tests() -> None:
       global _GATE
       _GATE = None


   class BudgetGateCallbackHandler(BaseCallbackHandler):
       def __init__(self, gate: BudgetGate | None = None) -> None:
           self._gate = gate or get_budget_gate()

       def on_llm_start(
           self,
           serialized: dict[str, Any],
           prompts: list[str],
           *,
           run_id: UUID,
           metadata: dict[str, Any] | None = None,
           **kwargs: Any,
       ) -> None:
           try:
               self._gate.check_or_raise()
           except BudgetExceededError as exc:
               role = (metadata or {}).get("function_role", "unknown")
               logger.warning(
                   "LLM call blocked by budget gate: role={} spend={} budget={}",
                   role,
                   exc.current_spend,
                   exc.budget,
               )
               raise

       def on_llm_end(
           self,
           response: LLMResult,
           *,
           run_id: UUID,
           metadata: dict[str, Any] | None = None,
           **kwargs: Any,
       ) -> None:
           md = metadata or {}
           role = md.get("function_role", "unknown")  # not used here; logged elsewhere
           provider_raw = md.get("provider")
           provider = (
               provider_raw if isinstance(provider_raw, LLMProvider)
               else LLMProvider(provider_raw) if provider_raw
               else None
           )
           model = md.get("model")
           if provider is None or not model:
               logger.warning("budget callback: missing provider/model metadata")
               return
           usage = (response.llm_output or {}).get("token_usage") or {}
           input_tokens = int(usage.get("prompt_tokens") or usage.get("input_tokens") or 0)
           output_tokens = int(usage.get("completion_tokens") or usage.get("output_tokens") or 0)
           cost = cost_estimate(provider, model, input_tokens, output_tokens)
           self._gate.record(cost)

       def on_llm_error(self, error: BaseException, **kwargs: Any) -> None:
           # Não conta — call falhou, sem token consumido (alinhado com PRD §7.5.9).
           return None
   ```

2. Modificar `polaris/llm/factory.py::get_llm`:
   ```python
   def get_llm(role: str, *, session: Session | None = None) -> Any:
       if not role:
           raise ValueError("role must not be empty")
       if session is None:
           ctx = get_session()
       else:
           ctx = nullcontext(session)
       with ctx as effective_session:
           config = LLMConfigService(effective_session).load_or_default()
       try:
           build = _PROVIDER_FACTORIES[config.provider]
       except KeyError as err:
           raise ValueError(f"provider {config.provider} not supported by get_llm") from err
       chat = build(config.model, config.api_key, role)
       from polaris.llm.budget import BudgetGateCallbackHandler  # lazy
       from polaris.llm.usage_callback import UsageCallbackHandler  # lazy

       return chat.with_config(
           callbacks=[BudgetGateCallbackHandler(), UsageCallbackHandler()],
           tags=[role],
           metadata={
               "function_role": role,
               "provider": config.provider.value,
               "model": config.model,
           },
       )
   ```
   Ordem deliberada: `BudgetGateCallbackHandler` antes (pré-call check); `UsageCallbackHandler` depois (post-call persist).

3. Atualizar `polaris/llm/__init__.py`:
   ```python
   from polaris.llm.budget import (
       BudgetExceededError,
       BudgetGate,
       BudgetGateCallbackHandler,
       BudgetSnapshot,
       get_budget_gate,
   )
   from polaris.llm.defaults import default_model_for
   from polaris.llm.domain.llm_config import LLMConfig
   from polaris.llm.domain.llm_usage import LLMUsageRecord
   from polaris.llm.factory import get_llm
   from polaris.llm.mapper import LLMConfigMapper, LLMUsageMapper
   from polaris.llm.pricing import PRICING_TABLE, ModelPrice, cost_estimate, is_known
   from polaris.llm.repository import LLMConfigRepository, LLMUsageRepository
   from polaris.llm.service import LLMConfigService
   from polaris.llm.usage_callback import UsageCallbackHandler

   __all__ = [
       "BudgetExceededError",
       "BudgetGate",
       "BudgetGateCallbackHandler",
       "BudgetSnapshot",
       "LLMConfig",
       "LLMConfigMapper",
       "LLMConfigRepository",
       "LLMConfigService",
       "LLMUsageMapper",
       "LLMUsageRecord",
       "LLMUsageRepository",
       "ModelPrice",
       "PRICING_TABLE",
       "UsageCallbackHandler",
       "cost_estimate",
       "default_model_for",
       "get_budget_gate",
       "get_llm",
       "is_known",
   ]
   ```

4. Validar:
   - `pytest tests/unit/llm tests/integration/llm -v` — todos passam.
   - `pytest` — suíte completa continua passando.
   - `ruff check polaris tests` — limpo.

**Convenções obrigatórias:**

- Código em inglês.
- **Singleton thread-unsafe deliberado** — comentário inline justifica.
- **Refresh failure não derruba caller** — observabilidade é best-effort.
- `>` (não `>=`) em comparação spend vs budget — alinhado com PRD literal.
- `LLM_MONTHLY_BUDGET_USD=0` desabilita gate — primeiro check no `check_or_raise`.
- Lazy imports em `factory.py` para evitar ciclos.
- Reset singleton em testes via `_reset_for_tests()` — função pública para os testes (underscore documenta uso restrito).

---

### Grupo 3 — Refatoração (opcional)

Se o agente do Grupo 2 perceber duplicação significativa de `_extract_tokens` entre `usage_callback.py` e `budget.py`, mover para `polaris/llm/_token_extract.py`:

```python
def extract_tokens(response: LLMResult) -> tuple[int, int]:
    output = response.llm_output or {}
    usage = output.get("token_usage") or output.get("usage") or {}
    input_tokens = int(usage.get("prompt_tokens") or usage.get("input_tokens") or 0)
    output_tokens = int(usage.get("completion_tokens") or usage.get("output_tokens") or 0)
    return input_tokens, output_tokens
```

E atualizar tanto `usage_callback._extract_tokens` quanto a versão inline em `budget.py` para chamar `extract_tokens`. Manter testes verdes.

Não é obrigatório — extração é trivial e o trade-off de mais um arquivo vs. duplicação 2× não é definitivo. Decisão fica com o implementador.

---

## Condição de Conclusão

- Todos os critérios de aceitação do `spec.md` satisfeitos.
- `pytest tests/unit/llm tests/integration/llm` passa.
- `ruff check polaris tests` passa.
- Atualizar `.specs/state.md`: setar `13_llm_budget_gate` para `concluida`.
- Registrar em `.specs/notes.md`:
  - Singleton `_GATE` é estado de módulo — fixture autouse limpa entre testes via `_reset_for_tests()`. Em produção single-process, persiste pela vida do container.
  - Cache permissivo em cold-start failure — trade-off documentado: melhor passar uma chamada errada do que travar o sistema.
  - Ordem dos callbacks em `get_llm`: budget primeiro (precall), usage depois (postcall). Mudar a ordem altera semântica.
  - `LLM_MONTHLY_BUDGET_USD=0` desabilita gate — útil para dev local; documentado em `.env.example` (feature 01) já cobre.
