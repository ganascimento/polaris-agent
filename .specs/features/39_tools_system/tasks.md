# Tasks — Feature 39: tools_system

## Antes de Começar

Leia antes de escrever qualquer linha:

- `.specs/features/39_tools_system/spec.md`
- `CLAUDE.md`:
  - "Em `polaris/tools/`: 1 arquivo por grupo"
  - "Pydantic v2"; "Sem `print`, só `loguru`"
  - "Service não comita"
- `.specs/prd.md` [§5.6.4](../../prd.md#564-localização-i18n), [§6.2.3](../../prd.md#623-investimentos--mercado), [§7.5.6.2](../../prd.md#7562-configuração-do-llm), [§7.5.6.5](../../prd.md#7565-stats--observabilidade), [§7.5.9](../../prd.md#759-controle-de-orçamento-de-llm)
- `.specs/tools.md` [§6.6](../../tools.md#66-grupo-system)
- `.specs/schema.md` — `llm_config`, `llm_usage`, `market_rate`, `alert_history`, `fixed_expense_entry`, `debate_session`
- `.specs/notes.md` — feature 09 (singleton + `updated_at` em values), feature 12 (callback de usage), feature 13 (`BudgetGate` snapshot), feature 16 (CLI llm — não expõe key), feature 42 (`LocaleConfigService`)
- `.specs/features/33_tool_loader_dispatcher/spec.md` — `Result`, registry
- `.specs/features/34_tools_expenses/spec.md` — padrão schemas + tools
- `polaris/i18n/service.py` (feature 42) — `LocaleConfigService.current()` / `.set()`
- `polaris/llm/config_service.py` (feature 09) — `LLMConfigService`
- `polaris/llm/budget.py` (feature 13) — `BudgetGate.snapshot()`
- `polaris/market/repository.py` (feature 66) — `MarketRateRepository`, `unit_for_key`
- `polaris/db/models/{llm_config,llm_usage,market_rate,alert_history,fixed_expense_entry,debate_session}.py`
- `polaris/tools/system.py` (stub)

Não ler:

- Specs de features 36-38 (irmãs)
- Specs do bloco 1.7 (debate — só lemos `debate_session`)

---

## Plano de Execução

TDD aplica — agregação de `llm_usage`, repo do `market_rate`, tools com fronteiras nas tabelas existentes.

- **Grupo 1 — testes** (sequencial, **pausa para aprovação**): unit (schemas, aggregate_for_month) + integration (market repo, llm stats, tools).
- **Grupo 2 — schemas + helper aggregate** (paralelo com 3): código sem dep em service; `polaris/market/` já vem da feature 66.
- **Grupo 3 — tools wiring** (sequencial após 2): popular `polaris/tools/system.py`.

---

### Grupo 1 — Testes (um agente)

**Tarefa:** escrever testes — sem implementar.

1. Estrutura:
   - `tests/unit/tools/test_system_schemas.py`
   - `tests/unit/llm/test_usage_stats.py`
   - `tests/integration/llm/test_usage_stats.py`
   - `tests/integration/tools/test_tools_system.py`

2. Cobertura conforme spec.md "Tests (unit)" e "Tests (integration)". Notas:
   - **`aggregate_for_month`:** popular `llm_usage` com 5 entries em 2 meses distintos, função roles distintos, modelos distintos; assert agregação correta para mês alvo
   - **Erros somam tokens:** entry com `error="..."` E `input_tokens=100` → conta 100 em `total_input_tokens` E +1 em `error_count`
   - **`get_llm_config` não vaza key:** popular `llm_config` com `api_key="sk-secret"`; chamar tool; assert que `"sk-secret"` não está em `result.data.values()`
   - **`get_system_status` com DB vazio:** todos os 4 signals retornam `null`
   - **`update_market_rate` delega ao repo da feature 66:** chamar 2x com a mesma key, valores diferentes; assert linha única no DB com value mais recente
   - **`get_llm_stats` budget:** mock `BudgetGate.snapshot()` retornando `{spent_usd: Decimal("3.5"), budget_usd: Decimal("5"), pct_used: Decimal("70")}`; assert tool retorna esses valores

3. **Parar após criar testes.** Aguardar aprovação.

---

### Grupo 2 — Schemas + aggregate helper (um agente, paralelo com 3, após aprovação)

**Tarefa:** entregar schemas e helper de stats. A slice `polaris/market/` é pré-requisito entregue pela feature 66; não recriar aqui.

1. Criar `polaris/tools/_schemas/system.py` com os 7 schemas listados na spec.md.

2. Confirmar a fronteira da feature 66:
   - `MarketRateRepository(session).list_all()`
   - `MarketRateRepository(session).upsert(key, value, unit, updated_at)`
   - `unit_for_key(key) -> str`
   Se os nomes finais diferirem, atualizar esta feature para consumir a API real em vez de duplicar a slice.

3. Criar `polaris/llm/usage_stats.py` (verificar primeiro se já existe — estender se sim):
   ```python
   from collections import defaultdict
   from collections.abc import Iterable
   from datetime import UTC, datetime
   from decimal import Decimal
   from typing import Any

   from sqlalchemy import select
   from sqlalchemy.orm import Session

   from polaris.db.models.llm_usage import LLMUsageModel


   def aggregate_for_month(session: Session, reference_month: str) -> dict[str, Any]:
       y, m = (int(x) for x in reference_month.split("-"))
       start = datetime(y, m, 1, tzinfo=UTC)
       if m == 12:
           end = datetime(y + 1, 1, 1, tzinfo=UTC)
       else:
           end = datetime(y, m + 1, 1, tzinfo=UTC)

       stmt = select(LLMUsageModel).where(
           LLMUsageModel.timestamp >= start, LLMUsageModel.timestamp < end
       )
       rows: Iterable[LLMUsageModel] = session.scalars(stmt).all()

       total_in = 0
       total_out = 0
       total_cost = Decimal("0")
       call_count = 0
       error_count = 0
       by_role: dict[str, dict[str, Any]] = defaultdict(
           lambda: {"input_tokens": 0, "output_tokens": 0, "cost_usd": Decimal("0"), "calls": 0}
       )
       by_model: dict[str, dict[str, Any]] = defaultdict(
           lambda: {"input_tokens": 0, "output_tokens": 0, "cost_usd": Decimal("0"), "calls": 0}
       )

       for r in rows:
           total_in += r.input_tokens or 0
           total_out += r.output_tokens or 0
           total_cost += r.cost_estimate or Decimal("0")
           call_count += 1
           if r.error:
               error_count += 1
           role_bucket = by_role[r.function_role]
           role_bucket["input_tokens"] += r.input_tokens or 0
           role_bucket["output_tokens"] += r.output_tokens or 0
           role_bucket["cost_usd"] += r.cost_estimate or Decimal("0")
           role_bucket["calls"] += 1
           model_bucket = by_model[r.model]
           model_bucket["input_tokens"] += r.input_tokens or 0
           model_bucket["output_tokens"] += r.output_tokens or 0
           model_bucket["cost_usd"] += r.cost_estimate or Decimal("0")
           model_bucket["calls"] += 1

       return {
           "reference_month": reference_month,
           "total_input_tokens": total_in,
           "total_output_tokens": total_out,
           "total_cost_usd": total_cost,
           "call_count": call_count,
           "error_count": error_count,
           "by_role": dict(by_role),
           "by_model": dict(by_model),
       }
   ```

4. Validar `pytest tests/unit/llm/test_usage_stats.py tests/integration/llm/test_usage_stats.py tests/unit/tools/test_system_schemas.py -v` passa.

---

### Grupo 3 — Tools wiring (um agente, sequencial após 2)

**Tarefa:** popular `polaris/tools/system.py` com 7 tools.

1. Modificar `polaris/tools/system.py`:
   ```python
   from datetime import UTC, datetime
   from decimal import Decimal

   from langchain_core.tools import StructuredTool
   from sqlalchemy import select

   from polaris.config.settings import get_settings
   from polaris.db.engine import get_session
   from polaris.db.enums import DebateStatus
   from polaris.db.models.alert_history import AlertHistoryModel
   from polaris.db.models.debate_session import DebateSessionModel
   from polaris.db.models.fixed_expense_entry import FixedExpenseEntryModel
   from polaris.i18n.repository import LocaleConfigRepository
   from polaris.i18n.service import LocaleConfigService
   from polaris.llm.budget import BudgetGate  # singleton; check actual import path
   from polaris.llm.config_service import LLMConfigService
   from polaris.llm.usage_stats import aggregate_for_month
   from polaris.market.repository import MarketRateRepository, unit_for_key
   from polaris.tools._schemas.system import (
       GetLlmConfigInput,
       GetLlmStatsInput,
       GetLocaleInput,
       GetMarketRatesInput,
       GetSystemStatusInput,
       SetLocaleInput,
       UpdateMarketRateInput,
   )
   from polaris.tools.envelope import Result
   from polaris.tools.registry import ToolContext, ToolGroup, register_group


   META_TOOL_DESCRIPTION = (
       "system configuration: locale, LLM provider/model/usage stats, "
       "market rates (CDI/Selic/inflation), system status"
   )


   def _get_locale(_args: GetLocaleInput) -> Result:
       with get_session() as session:
           db_value = LocaleConfigRepository(session).load()
       if db_value is not None:
           return Result.from_ok({"locale": db_value.locale, "source": "db"})
       env_value = get_settings().locale
       if env_value:
           return Result.from_ok({"locale": env_value, "source": "env"})
       return Result.from_ok({"locale": "pt-BR", "source": "default"})


   def _set_locale(args: SetLocaleInput) -> Result:
       with get_session() as session:
           try:
               LocaleConfigService(session).set(args.locale)
               session.commit()
           except Exception:
               session.rollback()
               raise
       return Result.from_ok({"locale": args.locale})


   def _get_llm_config(_args: GetLlmConfigInput) -> Result:
       with get_session() as session:
           config = LLMConfigService(session).load_or_default()
           session.commit()
       return Result.from_ok(
           {
               "provider": config.provider.value if hasattr(config.provider, "value") else config.provider,
               "model": config.model,
               "key_configured": bool(config.api_key),
           }
       )


   def _get_llm_stats(args: GetLlmStatsInput) -> Result:
       now = datetime.now(UTC)
       reference_month = args.reference_month or now.strftime("%Y-%m")
       with get_session() as session:
           stats = aggregate_for_month(session, reference_month)
       budget_snapshot = BudgetGate.singleton().snapshot() if hasattr(BudgetGate, "singleton") else {}
       data = {
           "reference_month": reference_month,
           "total_input_tokens": stats["total_input_tokens"],
           "total_output_tokens": stats["total_output_tokens"],
           "total_cost_usd": str(stats["total_cost_usd"].quantize(Decimal("0.0001"))),
           "call_count": stats["call_count"],
           "error_count": stats["error_count"],
           "by_role": {
               role: {**vals, "cost_usd": str(vals["cost_usd"].quantize(Decimal("0.0001")))}
               for role, vals in stats["by_role"].items()
           },
           "by_model": {
               model: {**vals, "cost_usd": str(vals["cost_usd"].quantize(Decimal("0.0001")))}
               for model, vals in stats["by_model"].items()
           },
           "budget": budget_snapshot,
       }
       return Result.from_ok(data)


   def _get_market_rates(_args: GetMarketRatesInput) -> Result:
       with get_session() as session:
           rates = MarketRateRepository(session).list_all()
       return Result.from_ok(
           {
               "rates": [
                   {
                       "key": r.key,
                       "value": str(r.value),
                       "unit": r.unit,
                       "updated_at": r.updated_at.isoformat() if r.updated_at else None,
                   }
                   for r in rates
               ]
           }
       )


   def _update_market_rate(args: UpdateMarketRateInput) -> Result:
       now = datetime.now(UTC)
       unit = unit_for_key(args.key)
       with get_session() as session:
           try:
               rate = MarketRateRepository(session).upsert(
                   key=args.key, value=args.value, unit=unit, updated_at=now
               )
               session.commit()
           except Exception:
               session.rollback()
               raise
       return Result.from_ok(
           {
               "key": rate.key,
               "value": str(rate.value),
               "unit": rate.unit,
               "updated_at": rate.updated_at.isoformat() if rate.updated_at else None,
           }
       )


   def _get_system_status(_args: GetSystemStatusInput) -> Result:
       now = datetime.now(UTC)
       settings = get_settings()
       with get_session() as session:
           # last alert
           stmt_alert = select(AlertHistoryModel).order_by(
               AlertHistoryModel.triggered_at.desc()
           ).limit(1)
           last_alert = session.scalars(stmt_alert).first()
           # last materialization (max reference_month)
           stmt_entry = select(FixedExpenseEntryModel.reference_month).order_by(
               FixedExpenseEntryModel.reference_month.desc()
           ).limit(1)
           last_mat = session.scalar(stmt_entry)
           # last completed debate
           stmt_debate = select(DebateSessionModel).where(
               DebateSessionModel.status == DebateStatus.completed
           ).order_by(DebateSessionModel.updated_at.desc()).limit(1)
           last_debate = session.scalars(stmt_debate).first()
       return Result.from_ok(
           {
               "now": now.isoformat(),
               "timezone": settings.timezone,
               "last_alert_triggered_at": (
                   last_alert.triggered_at.isoformat() if last_alert else None
               ),
               "last_materialization_month": last_mat,
               "last_debate_completed_at": (
                   last_debate.updated_at.isoformat() if last_debate else None
               ),
           }
       )


   def get_tools(context: ToolContext | None = None) -> list[StructuredTool]:
       return [
           StructuredTool.from_function(
               name="get_locale",
               description="Return the active presentation locale and its source.",
               func=_get_locale,
               args_schema=GetLocaleInput,
           ),
           StructuredTool.from_function(
               name="set_locale",
               description="Persist the active presentation locale (pt-BR or en-US).",
               func=_set_locale,
               args_schema=SetLocaleInput,
           ),
           StructuredTool.from_function(
               name="get_llm_config",
               description="Return the active LLM provider and model (api_key is never exposed).",
               func=_get_llm_config,
               args_schema=GetLlmConfigInput,
           ),
           StructuredTool.from_function(
               name="get_llm_stats",
               description="Return token counts, cost, and budget for a reference month.",
               func=_get_llm_stats,
               args_schema=GetLlmStatsInput,
           ),
           StructuredTool.from_function(
               name="get_market_rates",
               description="List configured market rates (CDI, Selic, inflation, benchmark).",
               func=_get_market_rates,
               args_schema=GetMarketRatesInput,
           ),
           StructuredTool.from_function(
               name="update_market_rate",
               description="Update a market rate value for the agent_investments perspective.",
               func=_update_market_rate,
               args_schema=UpdateMarketRateInput,
           ),
           StructuredTool.from_function(
               name="get_system_status",
               description="Return high-level system signals: last alert, last materialization, last debate, current time.",
               func=_get_system_status,
               args_schema=GetSystemStatusInput,
           ),
       ]


   register_group(
       ToolGroup(
           name="system",
           meta_tool_description=META_TOOL_DESCRIPTION,
           get_tools=get_tools,
       )
   )
   ```

2. Verificar fronteiras:
   - `BudgetGate.singleton().snapshot()` — confirmar caminho real do método na feature 13. Se não existir, criar `BudgetGate.snapshot()` mínimo retornando `{spent_usd, budget_usd, pct_used}` em USD strings; documentar como ajuste decorrente desta feature.
   - `LLMConfigService.load_or_default()` — confirmar (feature 09)
   - `LocaleConfigRepository.load()` — confirmar (feature 42)

3. Validar:
   - `pytest tests/integration/tools/test_tools_system.py -v` passa
   - `pytest` (suíte completa) passa
   - `ruff check polaris tests` passa

**Convenções obrigatórias:**

- Code em inglês
- `loguru` em logs; sem `print`
- Tools owns_session
- Pydantic v2 em todos os schemas
- Decimal em monetários
- Sem migration de schema
- `get_llm_config` **nunca** retorna api_key — test enforce explícito

---

## Condição de Conclusão

- Todos os critérios de aceitação do `spec.md` satisfeitos
- `pytest tests/unit/tools/test_system_schemas.py tests/unit/llm/test_usage_stats.py tests/integration/llm/test_usage_stats.py tests/integration/tools/test_tools_system.py` passa
- `pytest` (suíte completa) passa
- `ruff check polaris tests` passa
- Atualizar `.specs/state.md`: `39_tools_system` → `concluida`
- Registrar em `.specs/notes.md`:
  - **Feature 39 — `polaris/tools/system.py` populado** com 7 tools (locale show/set, llm config show, llm stats, market rates list/update, system status). Market rates usam a slice `polaris/market/` entregue pela feature 66.
  - **`polaris/llm/usage_stats.py::aggregate_for_month(session, reference_month)`** consolida agregação de `llm_usage` reusada por `get_llm_stats` (esta feature) e `polaris stats` (feature 67 quando chegar).
  - **`get_llm_config` nunca expõe `api_key`** — schema retorna só `{provider, model, key_configured: bool}`. Test enforce explícito para regressão.
  - **`update_market_rate` valida `key` via Literal Pydantic** — só aceita as 4 chaves de PRD §6.2.3 (`cdi_yearly`, `selic_yearly`, `inflation_yearly`, `user_benchmark_pct_of_cdi`). `unit` inferido do helper `unit_for_key` (não passado pelo usuário).
  - **`get_system_status` agrega 4 sinais** sem fazer LLM call — útil pra debug/monitoramento via chat. Pode evoluir conforme aparecerem perguntas frequentes.
