# Feature 36 — tools_forecasts

## Objetivo

Entregar o **grupo `forecasts`** de tools — projeções e detecção de padrões. Cobre PRD §5.3 (detecção de padrões) e PRD §5.5 (saldo projetado, liberação de custo futuro). Sem ele, perguntas como "qual meu saldo projetado?" / "quanto vai liberar dos cartões nos próximos 3 meses?" / "tô gastando mais em alimentação que de costume?" caem num grupo vazio.

A feature entrega ~5 tools registradas em `polaris/tools/forecasts.py::get_tools()`. Mesmo padrão das features 34 e 35 — schemas Pydantic v2 em `polaris/tools/_schemas/forecasts.py`, handlers em `polaris/tools/forecasts.py`, owns_session pattern.

A feature **introduz uma slice DDD nova** — `polaris/forecasts/` (até agora não existe). Layout simples (orchestration/adapter): `service.py` + `_helpers.py` + `_patterns.py` (regras de detecção em `polaris/forecasts/domain/services/`). Sem repository próprio: lê dos repos existentes (expenses, cards, bank_transaction) e agrega — não persiste nada.

Tools entregues (alinhadas com tools.md §6.3):

| Tool                        | Tipo  | Função                                                                                                                        |
| --------------------------- | ----- | ----------------------------------------------------------------------------------------------------------------------------- |
| `forecast_month_close`      | read  | Projeção do saldo no fim do mês corrente (PRD §5.5; saldo projetado = saldo atual + entradas previstas - saídas previstas)    |
| `forecast_card_freed`       | read  | Quanto vai liberar nos próximos N meses pela terminação de parcelas (`credit_card_purchase.last_installment_month`)           |
| `get_active_commitments`    | read  | Compromissos longos ativos (`long_term_commitment` com pelo menos 1 entry futura) com remaining e total                       |
| `compare_months`            | read  | Comparativo entre 2 ou mais meses: gasto total, breakdown por categoria, delta absoluto e percentual                          |
| `get_pattern_insights`      | read  | Surfaca os 3 padrões de PRD §5.3 — categoria acima da média (>30% sobre últimos 3 meses), concentração no fim do mês (>60% após dia 20), subida sustentada (3 meses seguidos crescendo) |

Decisões deliberadas:

- **`forecast_month_close` é determinístico (sem LLM)** — saldo atual a partir de soma do `bank_transaction.value` (com sinal) até `now`; somar `fixed_expense_entry` em aberto até fim do mês (saídas projetadas); somar parcelas de cartão a vencer (faturas `draft` com `due_date` no mês). Retorno: `{"current_balance": "...", "projected_balance_eom": "...", "outflows_remaining": "...", "expected_card_payments": "...", "open_fixed_expenses_count": N, "reference_date": "..."}`. Para "entradas previstas" (rendimentos), MVP **não tenta prever** — usa só o já entrado em `bank_transaction.value > 0`. Razão: PRD §5.5 não menciona scheduling de rendimento; LLM-derived income é ruidoso.
- **`forecast_card_freed`** itera sobre `credit_card_purchase` ativas (`installments_remaining > 0`), agrega por mês: pra cada compra, no mês em que `last_installment_month` cai, o `monthly_value` "libera". Retorno: `{"by_month": {"2026-05": "350.00", "2026-06": "0.00", "2026-07": "1200.00"}, "total_freed": "1550.00", "horizon_months": N}`.
- **`get_active_commitments`** — `long_term_commitment` ativos: aqueles cujos templates (`fixed_expense_template.commitment_id != None`) têm `active=true`. Retorno por commitment: `{commitment_id, description, category, monthly_value, total_installments, remaining_installments (computed), end_date, template_active}`. PRD invariante: `remaining_installments` calculado dinamicamente.
- **`compare_months`** — args: `reference_months: list[str]` (ex.: `["2026-04", "2026-03", "2026-02"]`); para cada mês: total de saídas, breakdown por categoria. Retorna delta % entre o mais recente e o anterior + média dos demais.
- **`get_pattern_insights`** — implementa as 3 regras de PRD §5.3 em SQL:
  - **Categoria acima da média**: para cada categoria, `current_month / mean(last_3_months) > 1.30` → flag
  - **Concentração no fim do mês**: das saídas do mês, somatório das ocorridas após dia 20 / total > 0.60 → flag
  - **Subida sustentada**: 3 meses seguidos com gasto na categoria crescendo (`m[-3] < m[-2] < m[-1]`) → flag
  Retorno: `{"insights": [{"type": "category_above_average", "category": "food", "current": "1500.00", "mean_3m": "1100.00", "delta_pct": 36.4}, ...]}`. Lista vazia quando nada disparou.
- **`get_pattern_insights` período padrão = mês corrente.** Aceita `reference_month` opcional.
- **Slice nova `polaris/forecasts/`** justifica-se por agregar lógica que não pertence a `expenses/` nem `cards/` (cross-domain — junta as duas + bank_transaction). Layout DDD orchestration/adapter:
  ```
  polaris/forecasts/
  ├── __init__.py
  ├── service.py             # ForecastsService(session) — methods consumed by tools
  ├── _helpers.py            # date math, month iterators
  └── domain/
      └── services/
          ├── month_close.py     # build_month_close_forecast(...)
          ├── card_freed.py      # build_card_freed_forecast(...)
          ├── compare.py         # compare_months(...)
          └── patterns.py        # detect_patterns(...) → list[Insight]
  ```
- **`ForecastsService` lê via repos existentes** — injeta `BankTransactionRepository`, `FixedExpenseEntryRepository`, `FixedExpenseTemplateRepository`, `CreditCardInvoiceRepository`, `CreditCardPurchaseRepository`, `LongTermCommitmentRepository` (este último pode não existir ainda — criar **mínimo** apenas se necessário; senão usar `FixedExpenseTemplateRepository.find_with_commitment`).
- **Sem cache** — agregações são SQL; volume single-user é baixo. Se virar gargalo, cache em memória aterrissa.
- **Datas alinhadas com `TIMEZONE`** — feature 36 aceita `now: datetime` injetado nas tools (default `datetime.now(UTC)`). Conversão para mês usa `now.astimezone(ZoneInfo(settings.timezone))` para alinhamento com PRD §7.5.2 — usuário pensa em "fim do mês" pelo timezone local.
- **Nenhuma tool desta feature é `write`** — todas read-only. Sem confirmação.
- **`compare_months` aceita até 12 meses** — `Field(max_length=12)` no schema. Limita custo e mantém output legível.
- **Insights ordenados por severidade** — categoria acima da média ordenada por `delta_pct desc`; subida sustentada idem; concentração no fim do mês é booleano singular.

Esta feature **não** entrega: tools de outros grupos, alertas (feature 47 implementa o catálogo mas usa SQL determinístico paralelo — não consome esta feature; podem aterrissar como serviço compartilhado depois), `LongTermCommitmentService` completo (apenas helpers mínimos).

Destrava: PRD §5.5 conversa "saldo projetado"; PRD §5.3 detecção de padrões via chat. Insights como dados pra debate (feature 38) podem reusar.

---

## Referência nos Specs

- CLAUDE.md: "Em `polaris/tools/`: 1 arquivo por grupo de tool"; "DDD incremental — slice CRUD simples ou orchestration/adapter"; "Service não comita"
- prd.md: [§5.3 Detecção de padrões](../../prd.md#53-detecção-de-padrões); [§5.5 Crítica de decisões financeiras](../../prd.md#55-crítica-de-decisões-financeiras) — saldo projetado, custo de oportunidade; [§5.1.2 Materialização](../../prd.md#512-ciclo-mensal--materialização-automática); [§5.1.5 Fatura](../../prd.md#515-fatura-do-cartão-de-crédito) — `last_installment_month`
- tools.md: [§6.3 Grupo `forecasts`](../../tools.md#63-grupo-forecasts) — lista prevista
- schema.md: [`bank_transaction`](../../schema.md#bank_transaction), [`fixed_expense_entry`](../../schema.md#fixed_expense_entry), [`credit_card_invoice`](../../schema.md#credit_card_invoice), [`credit_card_purchase`](../../schema.md#credit_card_purchase), [`long_term_commitment`](../../schema.md#long_term_commitment); invariantes "Saldo projetado" e "remaining_installments"
- use_cases.md: §5 ("qual meu saldo projetado?"); §8 (detecção de padrões — 3 insights)

---

## Arquivos Envolvidos

**Criar:**

- `polaris/forecasts/__init__.py`:
  - Re-exporta `ForecastsService`, `MonthCloseForecast`, `CardFreedForecast`, `Insight`
- `polaris/forecasts/service.py`:
  - `ForecastsService(session)`:
    - `forecast_month_close(*, reference_date=None) -> MonthCloseForecast`
    - `forecast_card_freed(*, horizon_months=6) -> CardFreedForecast`
    - `list_active_commitments(*, today) -> list[CommitmentDTO]`
    - `compare_months(reference_months: list[str]) -> CompareReport`
    - `detect_patterns(*, reference_month=None, today) -> list[Insight]`
- `polaris/forecasts/_helpers.py`:
  - `def iter_months(start: str, count: int, *, direction: Literal["forward", "backward"]) -> Iterator[str]`
  - `def first_day_of_month(reference_month: str) -> date`
  - `def last_day_of_month(reference_month: str) -> date`
  - `def previous_month(reference_month: str) -> str`
- `polaris/forecasts/domain/__init__.py` (vazio)
- `polaris/forecasts/domain/services/__init__.py` (vazio)
- `polaris/forecasts/domain/services/month_close.py`:
  - `@dataclass(frozen=True) class MonthCloseForecast`: `current_balance, projected_balance_eom, outflows_remaining, expected_card_payments, open_fixed_expenses_count, reference_date`
  - `def build_month_close_forecast(...) -> MonthCloseForecast` (puro)
- `polaris/forecasts/domain/services/card_freed.py`:
  - `@dataclass(frozen=True) class CardFreedForecast`: `by_month: dict[str, Decimal]`, `total_freed: Decimal`, `horizon_months: int`
  - `def build_card_freed_forecast(active_purchases, *, current_month, horizon_months) -> CardFreedForecast`
- `polaris/forecasts/domain/services/compare.py`:
  - `@dataclass(frozen=True) class CompareReport`: `months: dict[str, MonthSummary]`, `deltas: dict[str, DeltaInfo]`
  - `def compare_months(...) -> CompareReport`
- `polaris/forecasts/domain/services/patterns.py`:
  - `@dataclass(frozen=True) class Insight`: `type: Literal["category_above_average", "end_of_month_concentration", "sustained_increase"]`, `category: str | None`, `current: Decimal | None`, `mean_3m: Decimal | None`, `delta_pct: Decimal | None`, `extra: dict`
  - `def detect_patterns(*, current_month_spend_by_category, prev_3_months_spend_by_category, current_month_spend_by_day_bucket, last_3_months_history) -> list[Insight]`
- `polaris/tools/_schemas/forecasts.py`:
  - `class ForecastMonthCloseInput(BaseModel)`: `reference_date: date | None = None`
  - `class ForecastCardFreedInput(BaseModel)`: `horizon_months: int = Field(default=6, ge=1, le=24)`
  - `class GetActiveCommitmentsInput(BaseModel)`: (vazio)
  - `class CompareMonthsInput(BaseModel)`: `reference_months: list[str] = Field(min_length=2, max_length=12)`; validador YYYY-MM em cada item
  - `class GetPatternInsightsInput(BaseModel)`: `reference_month: str | None = None`
- `tests/unit/forecasts/__init__.py`
- `tests/unit/forecasts/test_helpers.py`
- `tests/unit/forecasts/test_month_close.py`
- `tests/unit/forecasts/test_card_freed.py`
- `tests/unit/forecasts/test_compare.py`
- `tests/unit/forecasts/test_patterns.py`
- `tests/unit/tools/test_forecasts_schemas.py`
- `tests/integration/forecasts/__init__.py`
- `tests/integration/forecasts/test_service.py` — service end-to-end com SQLite efêmero
- `tests/integration/tools/test_tools_forecasts.py`

**Modificar:**

- `polaris/tools/forecasts.py`:
  - Substituir stub; popular com 5 tools
  - Manter `register_group(...)`
- `polaris/expenses/repository.py`:
  - **(Se necessário)** adicionar `find_unpaid_in_month(reference_month) -> list[FixedExpenseEntry]` em `FixedExpenseEntryRepository`
  - **(Se necessário)** adicionar `aggregate_outflows_by_category_for_months(reference_months) -> dict[month, dict[category, Decimal]]` em `BankTransactionRepository` — ou usar `aggregate_by_category` da feature 34 múltiplas vezes
- `polaris/cards/repository.py`:
  - `InvoiceRepository`: `list_open_invoices_by_due_in_range(date_from, date_to) -> list[Invoice]` (status=draft, due_date entre as datas)
  - `CreditCardPurchaseRepository`: `list_active(...)` já existe (feature 35) — reusar

**Não modificar:**

- Schema do banco — sem migration
- `polaris/tools/{expenses,cards,alerts,analysis,system}.py`

---

## Critérios de Aceitação

**Schemas Pydantic**

- [ ] `extra="forbid"` em todos
- [ ] `ForecastCardFreedInput.horizon_months` ∈ [1, 24]
- [ ] `CompareMonthsInput.reference_months` mínimo 2, máximo 12; cada item formato `YYYY-MM`
- [ ] `GetPatternInsightsInput.reference_month` formato YYYY-MM ou None

**Helpers de data**

- [ ] `iter_months("2026-04", 3, direction="forward")` → `["2026-04", "2026-05", "2026-06"]`
- [ ] `iter_months("2026-04", 3, direction="backward")` → `["2026-04", "2026-03", "2026-02"]`
- [ ] `previous_month("2026-01")` → `"2025-12"`
- [ ] `first_day_of_month("2026-04")` → `date(2026, 4, 1)`
- [ ] `last_day_of_month("2026-02")` → `date(2026, 2, 28)` (não-bissexto); `last_day_of_month("2024-02")` → `date(2024, 2, 29)` (bissexto)

**`forecast_month_close`**

- [ ] `current_balance` = soma de `bank_transaction.value` (com sinal) até `reference_date` (default `now`)
- [ ] `outflows_remaining` = soma de `fixed_expense_entry.value` em aberto (`paid=false`) com `due_date` ≥ `reference_date` E ≤ último dia do mês
- [ ] `expected_card_payments` = soma de `credit_card_invoice.total_value` para invoices `status=draft` E `due_date` no mês corrente E ≥ `reference_date`
- [ ] `projected_balance_eom` = `current_balance - outflows_remaining - expected_card_payments`
- [ ] `open_fixed_expenses_count` = N fixed_expense_entry em aberto no mês
- [ ] Retorno em `Result.from_ok({"current_balance": "...", "projected_balance_eom": "...", "outflows_remaining": "...", "expected_card_payments": "...", "open_fixed_expenses_count": N, "reference_date": "...", "reference_month": "..."})` — Decimal serializado como string

**`forecast_card_freed`**

- [ ] Itera sobre `credit_card_purchase` ativas (`last_installment_month >= current_month`)
- [ ] Para cada compra: registra `monthly_value` no mês `last_installment_month` (mês em que esta parcela termina é o que libera no mês seguinte → trade-off de interpretação)
  - **Decisão:** "libera" no mês seguinte ao `last_installment_month` (esse é o mês em que o usuário não terá mais essa cobrança). Documentar no docstring
- [ ] Resposta agrega por mês até `current_month + horizon_months`
- [ ] `total_freed` = soma de todos os valores liberados no horizonte
- [ ] Meses sem nada → entry com valor `"0.00"`
- [ ] `Result.from_ok({"by_month": {...}, "total_freed": "...", "horizon_months": N})`

**`get_active_commitments`**

- [ ] Retorna commitments cujo template ligado tem `active=true`
- [ ] Cada item: `{commitment_id, description, category, monthly_value, total_value, total_installments, remaining_installments, end_date, start_date, template_id, template_active, template_description}`
- [ ] `remaining_installments` calculado dinamicamente — `total_installments - count(entries pagas com template_id)` ou pelo `last_installment_month` da template materializada (se aplicável)
- [ ] Lista vazia quando nenhum commitment ativo

**`compare_months`**

- [ ] `reference_months=["2026-04", "2026-03", "2026-02"]`
- [ ] Para cada mês: `{total_outflows: "...", by_category: {...}}`
- [ ] `deltas`: `{"2026-04_vs_2026-03": {"total_delta": "...", "total_delta_pct": ...}, ...}` — comparações sequenciais
- [ ] `Result.from_ok({"months": {...}, "deltas": {...}})`

**`get_pattern_insights`**

- [ ] Detecta **categoria acima da média**: `current / mean(prev 3 months) > 1.30` por categoria
- [ ] Detecta **concentração no fim do mês**: `sum(outflows after day 20) / total_outflows_month > 0.60`
- [ ] Detecta **subida sustentada**: 3 meses seguidos crescendo na mesma categoria
- [ ] Insights ordenados por `delta_pct desc` (ou severidade equivalente)
- [ ] Lista vazia quando nada dispara
- [ ] `Result.from_ok({"reference_month": "...", "insights": [...]})`

**Tests (unit)**

- [ ] Helpers — iteração de meses, last_day_of_month em fevereiro/abril
- [ ] `build_month_close_forecast` — caso simples: balance 1000, outflows 500, card payments 300 → projected 200
- [ ] `build_card_freed_forecast` — 2 compras com `last_installment_month` distintos, horizon=6
- [ ] `compare_months` — 3 meses, deltas
- [ ] `detect_patterns` — cenários por insight (category_above_average dispara; não dispara quando delta < 30%; concentration end of month; sustained increase)
- [ ] Schemas — todos os validadores

**Tests (integration)**

- [ ] `test_forecast_month_close_uses_bank_transaction_sum`
- [ ] `test_forecast_month_close_subtracts_open_entries`
- [ ] `test_forecast_month_close_subtracts_draft_invoices_due_in_month`
- [ ] `test_forecast_card_freed_aggregates_by_month`
- [ ] `test_forecast_card_freed_zero_when_no_active_purchases`
- [ ] `test_forecast_card_freed_horizon_respected`
- [ ] `test_get_active_commitments_filters_by_template_active`
- [ ] `test_compare_months_3_months`
- [ ] `test_compare_months_pct_delta`
- [ ] `test_get_pattern_insights_category_above_average_fires`
- [ ] `test_get_pattern_insights_concentration_end_of_month`
- [ ] `test_get_pattern_insights_sustained_increase`
- [ ] `test_get_pattern_insights_no_signals_returns_empty`

**Convenções**

- [ ] Code em inglês
- [ ] `loguru` em logs; sem `print`
- [ ] Tools owns_session
- [ ] `ForecastsService` não comita (mas não escreve nada — tudo read-only)
- [ ] Pydantic v2
- [ ] Decimal em monetários
- [ ] Sem migration de schema
- [ ] Domain services em `polaris/forecasts/domain/services/` são funções puras (sem I/O)
- [ ] `pytest` (suíte completa) passa
- [ ] `ruff check polaris tests` passa

---

## Fora do Escopo

- **Tools de cartão** — feature 35 cobre listagem e CRUD. Forecast é distinto.
- **Forecast com LLM** — o agente Investimentos (feature 57) faz comparativos macro; isso é diferente. `forecast_*` desta feature é determinístico.
- **Forecast > 24 meses** — schema permite até 24 (`horizon_months`); valores maiores fora de cap.
- **Persistência das previsões** — efêmero por design; cada chamada calcula. Cache em memória pode aterrissar se virar gargalo.
- **Detecção de outliers em transações individuais** — fora; insights são por categoria.
- **Insights baseados em histórico > 3 meses** — `sustained_increase` usa janela fixa de 3 meses (PRD §5.3 explícito). Janela variável fica para iteração.
- **Insights cross-categoria** ("gasto total subiu") — fora; PRD §5.3 lista 3 padrões fechados.
- **Previsão de income recorrente** — fora; MVP não modela receitas regulares.
- **Tools de simulação ("e se eu não comprasse X?")** — coberto por debate (feature 38) com snapshot incluindo cashflow_projection. Não duplicar aqui.
- **Comparativo entre cartões** — fora; user-driven (`compare_months` agrega tudo).
- **Suporte a `LongTermCommitmentRepository` completo** — só helpers mínimos pra `get_active_commitments`. CRUD via tool seria feature dedicada se aparecer demanda.
