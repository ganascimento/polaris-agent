# Tasks — Feature 36: tools_forecasts

## Antes de Começar

Leia antes de escrever qualquer linha:

- `.specs/features/36_tools_forecasts/spec.md`
- `CLAUDE.md`:
  - "Em `polaris/tools/`: 1 arquivo por grupo"
  - "DDD incremental — slice orchestration/adapter sem `domain/<entity>` mas com `domain/services/` se houver regra cross-entidade pura"
  - "Service não comita; entrypoint owns UoW" (read-only ainda assim)
- `.specs/prd.md` [§5.3](../../prd.md#53-detecção-de-padrões), [§5.5](../../prd.md#55-crítica-de-decisões-financeiras)
- `.specs/tools.md` [§6.3](../../tools.md#63-grupo-forecasts)
- `.specs/schema.md` — `bank_transaction`, `fixed_expense_entry`, `credit_card_invoice`, `credit_card_purchase`, `long_term_commitment`
- `.specs/notes.md` — feature 22-27 (slices, repos), feature 28 (taxonomia), feature 35 (CardsService.list_active_purchases)
- `.specs/features/33_tool_loader_dispatcher/spec.md` — `Result`, registry
- `.specs/features/34_tools_expenses/spec.md` — padrão schemas + tools
- `.specs/features/35_tools_cards/spec.md` — `installments_remaining` na entidade
- `polaris/expenses/repository.py`, `polaris/cards/repository.py` — repos consumidos
- `polaris/tools/forecasts.py` (stub)
- `polaris/tools/_schemas/expenses.py` — referência de estilo de schemas

Não ler:

- Specs de features 37, 38, 39 (irmãs)
- Specs de bloco 1.6 (alertas — paralelo, não consome esta feature)

---

## Plano de Execução

TDD aplica — domain services puros (math), service que junta repos, regras de detecção.

- **Grupo 1 — testes** (sequencial, **pausa para aprovação**): unit (helpers, domain services, schemas) + integration (service, tools).
- **Grupo 2 — slice forecasts (helpers + domain/services + schemas Pydantic)** (paralelo com 3): tudo que é puro, sem repo.
- **Grupo 3 — service + repository extensions** (paralelo com 2; final espera 2): junta repos com domain services.
- **Grupo 4 — tools wiring** (sequencial após 2+3): popular `polaris/tools/forecasts.py`.

---

### Grupo 1 — Testes (um agente)

**Tarefa:** escrever testes — sem implementar.

1. Estrutura:
   - `tests/unit/forecasts/__init__.py`
   - `tests/unit/forecasts/test_helpers.py` — `iter_months`, `previous_month`, `last_day_of_month`
   - `tests/unit/forecasts/test_month_close.py` — `build_month_close_forecast` (puro)
   - `tests/unit/forecasts/test_card_freed.py` — `build_card_freed_forecast` (puro)
   - `tests/unit/forecasts/test_compare.py` — `compare_months` (puro)
   - `tests/unit/forecasts/test_patterns.py` — `detect_patterns` (puro), 3 cenários por padrão
   - `tests/unit/tools/test_forecasts_schemas.py` — Pydantic
   - `tests/integration/forecasts/__init__.py`
   - `tests/integration/forecasts/test_service.py` — service end-to-end
   - `tests/integration/tools/test_tools_forecasts.py`

2. Cobertura conforme spec.md "Tests (unit)" e "Tests (integration)". Notas:
   - **Domain services puros:** alimentar com inputs sintéticos (`list[BankTransaction]`, `list[FixedExpenseEntry]`, `list[Invoice]`, `list[CreditCardPurchase]`); assert outputs determinísticos
   - **Patterns:**
     - `test_category_above_average_fires`: `food` corrente 1500, prev 3 months mean 1100 → delta 36% → fire
     - `test_category_above_average_no_fire`: delta 25% → no fire
     - `test_concentration_end_of_month_fires`: 700 após dia 20 / 1000 total → 70% → fire
     - `test_sustained_increase_fires`: m[-3]=500, m[-2]=600, m[-1]=700 → fire (estritamente crescente)
     - `test_sustained_increase_no_fire_when_drop`: 500, 600, 580 → no fire
     - `test_no_signals_empty_history` → lista vazia
   - **Service integration:**
     - `test_forecast_month_close_subtracts_outflows_and_card_payments`: popular bank_tx, entries, invoice draft; assert projected_balance
     - `test_forecast_card_freed_aggregates_by_month`: 2 compras com `last_installment_month` distintos
     - `test_get_pattern_insights_e2e`: popular bank_tx 4 meses, executar; assert insights

3. **Parar após criar testes.** Aguardar aprovação.

---

### Grupo 2 — Slice forecasts (helpers + domain + schemas) (um agente, paralelo com 3, após aprovação)

**Tarefa:** entregar tudo que é puro (sem repo).

1. Criar `polaris/forecasts/__init__.py` (placeholder; final preenchido no grupo 3).

2. Criar `polaris/forecasts/_helpers.py`:
   ```python
   import calendar
   from collections.abc import Iterator
   from datetime import date
   from typing import Literal


   def iter_months(start: str, count: int, *, direction: Literal["forward", "backward"]) -> Iterator[str]:
       y, m = (int(x) for x in start.split("-"))
       step = 1 if direction == "forward" else -1
       for _ in range(count):
           yield f"{y:04d}-{m:02d}"
           m += step
           if m == 13:
               m = 1
               y += 1
           elif m == 0:
               m = 12
               y -= 1


   def previous_month(reference_month: str) -> str:
       return next(iter_months(reference_month, 2, direction="backward"))  # first is itself; second is prev
       # Note: iter_months yields the start first; tweak helper or use indexing.
   ```
   **Bug a evitar:** o `iter_months` acima yields o start primeiro. Para `previous_month`, ajustar pra incrementar antes de yield ou usar indexing manual:
   ```python
   def previous_month(reference_month: str) -> str:
       y, m = (int(x) for x in reference_month.split("-"))
       m -= 1
       if m == 0:
           m = 12
           y -= 1
       return f"{y:04d}-{m:02d}"


   def first_day_of_month(reference_month: str) -> date:
       y, m = (int(x) for x in reference_month.split("-"))
       return date(y, m, 1)


   def last_day_of_month(reference_month: str) -> date:
       y, m = (int(x) for x in reference_month.split("-"))
       last = calendar.monthrange(y, m)[1]
       return date(y, m, last)
   ```

3. Criar `polaris/forecasts/domain/__init__.py` e `polaris/forecasts/domain/services/__init__.py` (vazios).

4. Criar `polaris/forecasts/domain/services/month_close.py`:
   ```python
   from dataclasses import dataclass
   from datetime import date
   from decimal import Decimal


   @dataclass(frozen=True)
   class MonthCloseForecast:
       current_balance: Decimal
       outflows_remaining: Decimal
       expected_card_payments: Decimal
       projected_balance_eom: Decimal
       open_fixed_expenses_count: int
       reference_date: date
       reference_month: str


   def build_month_close_forecast(
       *,
       reference_date: date,
       reference_month: str,
       bank_transaction_balance_until: Decimal,
       open_entries_due_in_remaining_month: list,
       draft_invoice_payments_in_remaining_month: list,
   ) -> MonthCloseForecast:
       outflows_remaining = sum((e.value for e in open_entries_due_in_remaining_month), Decimal("0"))
       expected_card_payments = sum(
           (i.total_value for i in draft_invoice_payments_in_remaining_month), Decimal("0")
       )
       projected = bank_transaction_balance_until - outflows_remaining - expected_card_payments
       return MonthCloseForecast(
           current_balance=bank_transaction_balance_until,
           outflows_remaining=outflows_remaining,
           expected_card_payments=expected_card_payments,
           projected_balance_eom=projected,
           open_fixed_expenses_count=len(open_entries_due_in_remaining_month),
           reference_date=reference_date,
           reference_month=reference_month,
       )
   ```

5. Criar `polaris/forecasts/domain/services/card_freed.py`:
   ```python
   from dataclasses import dataclass
   from decimal import Decimal


   @dataclass(frozen=True)
   class CardFreedForecast:
       by_month: dict[str, Decimal]
       total_freed: Decimal
       horizon_months: int


   def build_card_freed_forecast(
       *, active_purchases: list, current_month: str, horizon_months: int
   ) -> CardFreedForecast:
       from polaris.forecasts._helpers import iter_months

       horizon = list(iter_months(current_month, horizon_months + 1, direction="forward"))[1:]
       by_month: dict[str, Decimal] = {m: Decimal("0") for m in horizon}
       for p in active_purchases:
           # Liberation falls in the month AFTER last_installment_month.
           last = p.last_installment_month
           # find next month
           ly, lm = (int(x) for x in last.split("-"))
           lm += 1
           if lm == 13:
               lm = 1
               ly += 1
           freed_at = f"{ly:04d}-{lm:02d}"
           if freed_at in by_month:
               by_month[freed_at] += p.monthly_value
       total = sum(by_month.values(), Decimal("0"))
       return CardFreedForecast(by_month=by_month, total_freed=total, horizon_months=horizon_months)
   ```

6. Criar `polaris/forecasts/domain/services/compare.py`:
   ```python
   from dataclasses import dataclass, field
   from decimal import Decimal


   @dataclass(frozen=True)
   class MonthSummary:
       reference_month: str
       total_outflows: Decimal
       by_category: dict[str, Decimal]


   @dataclass(frozen=True)
   class DeltaInfo:
       total_delta: Decimal
       total_delta_pct: Decimal


   @dataclass(frozen=True)
   class CompareReport:
       months: dict[str, MonthSummary]
       deltas: dict[str, DeltaInfo]


   def compare_months(
       *, summaries: list[MonthSummary]
   ) -> CompareReport:
       months_dict = {s.reference_month: s for s in summaries}
       deltas: dict[str, DeltaInfo] = {}
       for i in range(len(summaries) - 1):
           recent = summaries[i]
           prev = summaries[i + 1]
           delta = recent.total_outflows - prev.total_outflows
           pct = (delta / prev.total_outflows * 100) if prev.total_outflows else Decimal("0")
           deltas[f"{recent.reference_month}_vs_{prev.reference_month}"] = DeltaInfo(
               total_delta=delta, total_delta_pct=pct.quantize(Decimal("0.01"))
           )
       return CompareReport(months=months_dict, deltas=deltas)
   ```

7. Criar `polaris/forecasts/domain/services/patterns.py`:
   ```python
   from dataclasses import dataclass, field
   from decimal import Decimal
   from typing import Any, Literal


   InsightType = Literal[
       "category_above_average",
       "end_of_month_concentration",
       "sustained_increase",
   ]


   @dataclass(frozen=True)
   class Insight:
       type: InsightType
       category: str | None = None
       current: Decimal | None = None
       mean_3m: Decimal | None = None
       delta_pct: Decimal | None = None
       extra: dict[str, Any] = field(default_factory=dict)


   CATEGORY_OVERAGE_THRESHOLD = Decimal("1.30")
   END_OF_MONTH_THRESHOLD = Decimal("0.60")


   def detect_patterns(
       *,
       current_month: str,
       current_spend_by_category: dict[str, Decimal],
       prev3_spend_by_category: dict[str, list[Decimal]],
       current_spend_after_day20: Decimal,
       current_total_outflows: Decimal,
   ) -> list[Insight]:
       insights: list[Insight] = []

       # Category above average
       above = []
       for cat, current in current_spend_by_category.items():
           prev_list = prev3_spend_by_category.get(cat, [])
           if len(prev_list) < 3:
               continue
           mean = sum(prev_list, Decimal("0")) / Decimal(len(prev_list))
           if mean == 0:
               continue
           ratio = current / mean
           if ratio > CATEGORY_OVERAGE_THRESHOLD:
               above.append(
                   Insight(
                       type="category_above_average",
                       category=cat,
                       current=current,
                       mean_3m=mean.quantize(Decimal("0.01")),
                       delta_pct=((ratio - 1) * 100).quantize(Decimal("0.01")),
                   )
               )
       above.sort(key=lambda i: i.delta_pct or Decimal("0"), reverse=True)
       insights.extend(above)

       # End of month concentration
       if current_total_outflows > 0:
           ratio = current_spend_after_day20 / current_total_outflows
           if ratio > END_OF_MONTH_THRESHOLD:
               insights.append(
                   Insight(
                       type="end_of_month_concentration",
                       extra={
                           "after_day_20": str(current_spend_after_day20),
                           "total": str(current_total_outflows),
                           "ratio": str(ratio.quantize(Decimal("0.0001"))),
                       },
                   )
               )

       # Sustained increase
       sustained = []
       for cat, history in prev3_spend_by_category.items():
           full = list(history) + [current_spend_by_category.get(cat, Decimal("0"))]
           if len(full) < 3:
               continue
           # Take last 3 (most recent)
           tail = full[-3:]
           if tail[0] < tail[1] < tail[2]:
               sustained.append(
                   Insight(
                       type="sustained_increase",
                       category=cat,
                       extra={
                           "values": [str(v) for v in tail],
                       },
                   )
               )
       insights.extend(sustained)

       return insights
   ```

8. Criar `polaris/tools/_schemas/forecasts.py` com os 5 schemas listados em spec.md.

9. Validar `pytest tests/unit/forecasts tests/unit/tools/test_forecasts_schemas.py -v` passa.

---

### Grupo 3 — Service + repos (um agente, paralelo com 2, após aprovação)

**Tarefa:** entregar `ForecastsService` + extensões mínimas de repos.

1. Modificar `polaris/expenses/repository.py`:
   - **`FixedExpenseEntryRepository`** — adicionar:
     - `find_unpaid_in_month(reference_month, *, due_from=None, due_to=None) -> list[FixedExpenseEntry]`
     - `aggregate_outflows_by_category_for_months(reference_months) -> dict[str, dict[str, Decimal]]` — opcional; pode delegar a `BankTransactionRepository`
   - **`BankTransactionRepository`** — adicionar:
     - `total_balance_until(date_until) -> Decimal` — soma com sinal
     - `aggregate_outflows_by_month_and_category(reference_months) -> dict[str, dict[str, Decimal]]` — para `compare_months` e `patterns`
     - `outflows_after_day_in_month(reference_month, *, day=20) -> Decimal` (somatório de `abs(value)` para `value < 0` E `occurred_at.day > day`)

2. Modificar `polaris/cards/repository.py`:
   - **`InvoiceRepository`** — adicionar `list_drafts_due_between(date_from, date_to) -> list[Invoice]` (status=draft)

3. Criar `polaris/forecasts/service.py`:
   ```python
   from datetime import UTC, date, datetime
   from decimal import Decimal

   from sqlalchemy.orm import Session

   from polaris.cards.repository import (
       CreditCardPurchaseRepository,
       InvoiceRepository,
   )
   from polaris.expenses.repository import (
       BankTransactionRepository,
       FixedExpenseEntryRepository,
       FixedExpenseTemplateRepository,
   )
   from polaris.forecasts._helpers import (
       first_day_of_month,
       iter_months,
       last_day_of_month,
       previous_month,
   )
   from polaris.forecasts.domain.services.card_freed import (
       CardFreedForecast,
       build_card_freed_forecast,
   )
   from polaris.forecasts.domain.services.compare import (
       CompareReport,
       MonthSummary,
       compare_months,
   )
   from polaris.forecasts.domain.services.month_close import (
       MonthCloseForecast,
       build_month_close_forecast,
   )
   from polaris.forecasts.domain.services.patterns import Insight, detect_patterns


   class ForecastsService:
       def __init__(self, session: Session) -> None:
           self._bank = BankTransactionRepository(session)
           self._entries = FixedExpenseEntryRepository(session)
           self._templates = FixedExpenseTemplateRepository(session)
           self._invoices = InvoiceRepository(session)
           self._purchases = CreditCardPurchaseRepository(session)

       def forecast_month_close(
           self, *, reference_date: date | None = None
       ) -> MonthCloseForecast:
           ref = reference_date or datetime.now(UTC).date()
           reference_month = ref.strftime("%Y-%m")
           balance = self._bank.total_balance_until(ref)
           open_entries = self._entries.find_unpaid_in_month(
               reference_month, due_from=ref, due_to=last_day_of_month(reference_month)
           )
           draft_invoices = self._invoices.list_drafts_due_between(
               ref, last_day_of_month(reference_month)
           )
           return build_month_close_forecast(
               reference_date=ref,
               reference_month=reference_month,
               bank_transaction_balance_until=balance,
               open_entries_due_in_remaining_month=open_entries,
               draft_invoice_payments_in_remaining_month=draft_invoices,
           )

       def forecast_card_freed(self, *, horizon_months: int = 6) -> CardFreedForecast:
           today = datetime.now(UTC).date()
           current_month = today.strftime("%Y-%m")
           active = self._purchases.list_active(card_id=None, current_month=current_month)
           return build_card_freed_forecast(
               active_purchases=active,
               current_month=current_month,
               horizon_months=horizon_months,
           )

       def list_active_commitments(self, *, today: date | None = None) -> list[dict]:
           # Para MVP: lista templates com commitment_id != None E active=true; resolve commitment via repo / lazy load.
           templates = self._templates.list_with_commitments(active_only=True)
           # Calcular remaining: pegar entries pagas com template_id == t.id
           result = []
           for t in templates:
               # ... agregação por commitment
               result.append({
                   "commitment_id": t.commitment_id,
                   "template_id": t.id,
                   "description": t.description,
                   "monthly_value": str(t.default_value),
                   "template_active": t.active,
                   # complementar com dados do commitment via outro repo se houver
               })
           return result

       def compare_months_report(self, *, reference_months: list[str]) -> CompareReport:
           # reference_months ordenado do mais recente ao mais antigo
           summaries: list[MonthSummary] = []
           agg = self._bank.aggregate_outflows_by_month_and_category(reference_months)
           for m in reference_months:
               by_cat = agg.get(m, {})
               total = sum(by_cat.values(), Decimal("0"))
               summaries.append(
                   MonthSummary(reference_month=m, total_outflows=total, by_category=by_cat)
               )
           return compare_months(summaries=summaries)

       def detect_patterns_report(
           self, *, reference_month: str | None = None
       ) -> list[Insight]:
           today = datetime.now(UTC).date()
           current = reference_month or today.strftime("%Y-%m")
           # Last 3 months prior to current
           months = list(iter_months(current, 4, direction="backward"))  # current + 3 prev
           agg = self._bank.aggregate_outflows_by_month_and_category(months)
           current_by_cat = agg.get(current, {})
           prev3_by_cat: dict[str, list[Decimal]] = {}
           for prev_m in months[1:]:
               for cat, val in agg.get(prev_m, {}).items():
                   prev3_by_cat.setdefault(cat, []).append(val)
           after_day20 = self._bank.outflows_after_day_in_month(current, day=20)
           total_outflows = sum(current_by_cat.values(), Decimal("0"))
           return detect_patterns(
               current_month=current,
               current_spend_by_category=current_by_cat,
               prev3_spend_by_category=prev3_by_cat,
               current_spend_after_day20=after_day20,
               current_total_outflows=total_outflows,
           )
   ```

4. Atualizar `polaris/forecasts/__init__.py` com re-exports finais (`ForecastsService`, dataclasses).

5. Validar `pytest tests/integration/forecasts/test_service.py -v` passa.

---

### Grupo 4 — Tools wiring (um agente, sequencial após 2+3)

**Tarefa:** popular `polaris/tools/forecasts.py` com 5 tools.

1. Modificar `polaris/tools/forecasts.py` seguindo padrão das features 34/35 — handlers privados com `with get_session()`, chamada ao `ForecastsService`, mapeamento para `Result.from_ok` (ou `from_fail` em caso de input inválido). Helpers para serialização de `Decimal` como string e dataclasses para dict.

2. Pontos específicos:
   - Em `_get_pattern_insights`, mapear cada `Insight` para dict com keys: `type, category, current (str|null), mean_3m (str|null), delta_pct (str|null), extra (dict)`
   - Em `_compare_months`, serializar `CompareReport.months` e `deltas` mantendo strings de `Decimal`

3. `register_group(...)` no fim — manter.

4. Validar:
   - `pytest tests/integration/tools/test_tools_forecasts.py -v` passa
   - `pytest` (suíte completa) passa
   - `ruff check polaris tests` passa

**Convenções obrigatórias:**

- Code em inglês
- `loguru` em logs; sem `print`
- Tools owns_session; serviço read-only mas mantém UoW por convenção
- Pydantic v2
- Decimal em monetários (nunca float)
- Domain services puros (sem I/O)
- Sem migration de schema

---

## Condição de Conclusão

- Todos os critérios de aceitação do `spec.md` satisfeitos
- `pytest tests/unit/forecasts tests/unit/tools/test_forecasts_schemas.py tests/integration/forecasts tests/integration/tools/test_tools_forecasts.py` passa
- `pytest` (suíte completa) passa
- `ruff check polaris tests` passa
- Atualizar `.specs/state.md`: `36_tools_forecasts` → `concluida`
- Registrar em `.specs/notes.md`:
  - **Feature 36 — slice `polaris/forecasts/` introduzida** (orchestration/adapter): `service.py` + `_helpers.py` + `domain/services/{month_close,card_freed,compare,patterns}.py`. Domain services são funções puras consumidas por `ForecastsService` que injeta repos das slices `expenses/`/`cards/`. **Onde aplicar:** debate (feature 53/57) pode reusar os domain services para popular `cashflow_projection` e `spending_patterns` no snapshot — funções puras facilitam.
  - **Forecast `card_freed` libera no mês seguinte ao `last_installment_month`** — interpretação documentada: a parcela final é cobrada no mês `last_installment_month`; o dinheiro fica disponível a partir do mês seguinte. Mude semântica se PRD evoluir.
  - **Pattern thresholds** (`CATEGORY_OVERAGE_THRESHOLD = 1.30`, `END_OF_MONTH_THRESHOLD = 0.60`) em `polaris/forecasts/domain/services/patterns.py`. PRD §5.3 fixa esses números no MVP; alterar requer atualizar os 3 testes correspondentes.
  - **`ForecastsService` é read-only** mas mantém UoW por convenção (entrypoint comita por consistência).
  - **`get_active_commitments`** depende de `FixedExpenseTemplateRepository.list_with_commitments(active_only=True)` — método novo. Resolver `LongTermCommitment` propriamente dito fica para feature dedicada quando aparecer; MVP entrega só visibilidade.
