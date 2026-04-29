# Feature 27 — monthly_materialization

## Objetivo

Entregar a **função idempotente** que materializa `fixed_expense_template` em `fixed_expense_entry` para um `reference_month` dado. Roda no dia 1 de cada mês via cron job (registro no scheduler é responsabilidade da feature [`49_morning_evening_jobs`](../../state.md)) — esta feature entrega só a função.

Conforme [PRD §5.1.2](../../prd.md#512-ciclo-mensal--materialização-automática) e [schema.md "Templates e entries" invariantes](../../schema.md#templates-e-entries):

- Lê `fixed_expense_template` com `active=true`
- Para cada template, cria uma `fixed_expense_entry` com `template_id`, `reference_month=YYYY-MM`, `description`/`category` denormalizados (cópia do template), `due_date` calculado (`primeiro_dia_do_mês + (due_day - 1)`, com clamping para meses curtos), `value=template.default_value`, `paid=false`, `paid_at=NULL`
- **Idempotente**: re-rodar não duplica entries — UNIQUE `(template_id, reference_month) WHERE template_id IS NOT NULL` ([schema.md](../../schema.md#chaves-únicas-constraints)). Persistência via `upsert` ([CLAUDE.md "Upsert é regra"](../../CLAUDE.md))
- **Templates `active=false` são ignorados** — não geram entries novas; entries antigas geradas a partir deles permanecem (verdade histórica)
- **Templates `long_term` quitados (`active=false` quando o usuário falou "quitei o financiamento")** também ignorados — mesma regra
- **Entries pontuais (template_id IS NULL)** **não** entram aqui — pontuais nascem via chat (feature `tools_expenses` 34)

A função é parte do `ExpensesService` (slice `polaris/expenses/`, introduzida pela feature 22). Estende:

- Adiciona `materialize_month(reference_month: str, *, now: datetime | None = None) -> MaterializationResult` ao `ExpensesService`
- Adiciona método `due_date_for_month(reference_month: str, due_day: int) -> date` no domínio (helper puro, mas mora no aggregate `FixedExpenseTemplate` ou em `polaris/expenses/_dates.py` — decisão: `_dates.py` para evitar inflar o aggregate)

A feature **não** registra cron job (feature 49). **Não** lida com mês passado (a função aceita qualquer `reference_month`; o cron decide qual chamar — sempre o do mês corrente no dia 1).

Destrava: feature 49 que registra o cron job invocando esta função no dia 1 de cada mês.

---

## Referência nos Specs

- CLAUDE.md: "Slice DDD: `expenses/` ‡"; "Upsert é regra"; "Camadas — controller (`scheduler/jobs/`), service, domain, repository"
- prd.md: [§5.1.2 Ciclo mensal — materialização automática](../../prd.md#512-ciclo-mensal--materialização-automática) — fonte primária; idempotência; verdade histórica
- prd.md: [§5.1.3 Tipos de gasto fixo](../../prd.md#513-tipos-de-gasto-fixo) — `recurring` vs. `long_term`; ambos materializados igualmente quando `active=true`
- schema.md: [`fixed_expense_template`](../../schema.md#fixed_expense_template), [`fixed_expense_entry`](../../schema.md#fixed_expense_entry); UNIQUE `(template_id, reference_month) WHERE template_id IS NOT NULL`; invariantes "Templates e entries"
- tools.md: — (não expõe tool diretamente; consumida por `scheduler/jobs/` e por `tools_expenses` futuro)
- use_cases.md: §3 ("Materialização mensal (fixed_expense_template → fixed_expense_entry) no dia 1")

---

## Arquivos Envolvidos

**Criar:**

- `polaris/expenses/_dates.py`:
  - `def due_date_for_month(reference_month: str, due_day: int) -> date` — calcula `date(year, month, min(due_day, last_day_of_month))`. Documenta o clamping (fevereiro com `due_day=31` vira `28` ou `29`)
  - `def parse_year_month(reference_month: str) -> tuple[int, int]` — valida `YYYY-MM`; raises `ValueError` se inválido
- `polaris/expenses/service.py` (estender):
  - `@dataclass class MaterializationResult`: `created: list[FixedExpenseEntry]`, `skipped_inactive: int`, `skipped_existing: int`, `reference_month: str`
  - `ExpensesService.materialize_month(self, reference_month: str, *, now: datetime | None = None) -> MaterializationResult`
- `tests/unit/expenses/test_dates.py`
- `tests/unit/expenses/test_materialize_month_pure.py` — não há lógica pura interessante além do `_dates`; testes do método `materialize_month` ficam em integration

**Modificar:**

- `polaris/expenses/service.py` — método novo
- `polaris/expenses/repository.py` (`FixedExpenseEntryRepository` introduzido pela feature 24) — adicionar:
  - `def upsert(self, entry: FixedExpenseEntry) -> FixedExpenseEntry` — conflict target `(template_id, reference_month)` com `conflict_where=text("template_id IS NOT NULL")`
  - `def list_for_reference_month(self, reference_month: str) -> list[FixedExpenseEntry]` — útil para validação/auditoria
- `tests/integration/expenses/test_materialize_month.py` (novo)

---

## Critérios de Aceitação

**`due_date_for_month` (puro)**

- [ ] `due_date_for_month("2026-04", 15)` → `date(2026, 4, 15)`
- [ ] `due_date_for_month("2026-02", 31)` → `date(2026, 2, 28)` (clamping a 28; 2026 não bissexto)
- [ ] `due_date_for_month("2024-02", 31)` → `date(2024, 2, 29)` (2024 bissexto)
- [ ] `due_date_for_month("2026-04", 0)` → `ValueError("due_day must be 1..31")`
- [ ] `due_date_for_month("2026-04", 32)` → `ValueError`
- [ ] `due_date_for_month("invalid", 10)` → `ValueError("reference_month must be YYYY-MM")`
- [ ] Função pura — sem I/O, sem session

**`parse_year_month` (puro)**

- [ ] `parse_year_month("2026-04")` → `(2026, 4)`
- [ ] `parse_year_month("invalid")` → `ValueError`
- [ ] `parse_year_month("2026-13")` → `ValueError("month must be 1..12")`
- [ ] `parse_year_month("2026-00")` → `ValueError`

**`FixedExpenseEntryRepository.upsert`**

- [ ] Usa `polaris.db.upsert.upsert_returning(... conflict_target=[FixedExpenseEntryModel.template_id, FixedExpenseEntryModel.reference_month], conflict_where=text("template_id IS NOT NULL"), values={...})`
- [ ] Re-upsert do mesmo `(template_id, reference_month)` **não** muda colunas mutáveis (description, category, value, due_date, paid) — **decisão**: na materialização, queremos preservar a verdade histórica + status de pagamento; portanto upsert tem `update={}` (apenas-`DO NOTHING` no conflito). **Implementação concreta**: usar `insert(...).on_conflict_do_nothing(index_elements=...)` em vez de `do_update`. Adicionar `def upsert_or_skip(...)` no helper de `polaris/db/upsert.py` se não existir, ou usar SQL direto
- [ ] Retorna a entidade existente (no caso de conflito) ou a recém-criada

**`materialize_month`**

- [ ] Lê `templates = self.template_repo.list_active()` (apenas templates `active=true`)
- [ ] Para cada template:
  - Calcula `due_date = due_date_for_month(reference_month, template.due_day)`
  - Cria entidade `FixedExpenseEntry(id=None, template_id=template.id, reference_month=reference_month, description=template.description, category=template.category, due_date=due_date, value=template.default_value, paid=False, paid_at=None)`
  - Chama `entry_repo.upsert_or_skip(entry)`:
    - Se conflito (já existe) → `skipped_existing += 1`; entidade existente retornada não entra em `result.created`
    - Se inserido → adiciona em `result.created`
- [ ] Não toca templates inativos (`skipped_inactive` = `count(templates inactive)` — para auditoria)
  - Mas **a query inicial já filtra ativos**; portanto `skipped_inactive` é informativo; obter via `list_all() - list_active()` ou via query separada
- [ ] **Service não comita** (entrypoint); ver "Integração com cron" abaixo
- [ ] Logs:
  - `info("materialize_month: starting for {} ({} active templates)", reference_month, count_active)`
  - `info("materialize_month: completed for {} (created={}, skipped_existing={}, skipped_inactive={})", ...)`

**Integração com cron (entrypoint)**

- [ ] Esqueleto do cron job em `polaris/scheduler/jobs/monthly_materialization.py` — criar **stub** que **não** registra no APScheduler (feature 45 e 49 fazem isso). Apenas a função pública:
  ```python
  def run_monthly_materialization(*, today: date | None = None) -> None:
      from polaris.db.engine import get_session
      from polaris.expenses import ExpensesService

      today = today or date.today()
      reference_month = f"{today.year:04d}-{today.month:02d}"
      with get_session() as session:
          try:
              ExpensesService(session).materialize_month(reference_month)
              session.commit()
          except Exception:
              session.rollback()
              raise
  ```
  Uso direto (CLI manual ou teste): `from polaris.scheduler.jobs.monthly_materialization import run_monthly_materialization; run_monthly_materialization()`
- [ ] Stub não importa APScheduler (não há dependência ainda na feature 27); imports vivem na feature 49
- [ ] Esse arquivo serve como **contrato** ao Schedule do registro futuro (feature 49 só fará o registro `@scheduled(cron="0 1 1 * *")` em torno dele)

**Tests (unit)**

- [ ] `test_due_date_april_15`
- [ ] `test_due_date_february_31_clamps_to_last_day_non_leap`
- [ ] `test_due_date_february_31_clamps_to_29_leap_year`
- [ ] `test_due_date_invalid_due_day_raises`
- [ ] `test_due_date_invalid_reference_month_raises`
- [ ] `test_parse_year_month_valid`
- [ ] `test_parse_year_month_invalid_format_raises`
- [ ] `test_parse_year_month_invalid_month_raises`

**Tests (integration)**

- [ ] `test_materialize_month_creates_entries_for_each_active_template` — 3 templates ativos, 0 entries → após `materialize_month("2026-04")`: 3 entries criados, todos com `paid=False`
- [ ] `test_materialize_month_idempotent_re_run_does_not_duplicate` — chamar 2× → 3 entries no total, `skipped_existing=3` no 2º resultado, `created=[]`
- [ ] `test_materialize_month_skips_inactive_templates` — 2 ativos, 1 inativo → 2 entries criados; `skipped_inactive=1`
- [ ] `test_materialize_month_due_date_calculated_per_month` — template com `due_day=15`, ref `2026-04` → entry com `due_date=2026-04-15`
- [ ] `test_materialize_month_due_date_clamped_for_february` — template com `due_day=31`, ref `2026-02` → entry com `due_date=2026-02-28`
- [ ] `test_materialize_month_denormalizes_description_and_category` — modifica template após criar entries; novo `materialize_month` em mês diferente preserva description/category antigos nas entries antigas (smoke do invariante)
- [ ] `test_materialize_month_preserves_paid_status_on_re_run` — entry pré-existente com `paid=True`; re-rodar `materialize_month` **não** sobrescreve para `paid=False` (o `upsert_or_skip` é DO NOTHING)
- [ ] `test_materialize_month_does_not_commit` — fixture session, chamar service, rollback → 0 entries persisted (prova UoW)
- [ ] `test_materialize_month_caller_commit_persists`
- [ ] `test_materialize_month_long_term_template_with_active_true_creates_entry` — templates `kind=long_term, active=true` são tratados igual a `recurring`
- [ ] `test_materialize_month_long_term_template_with_active_false_skipped`
- [ ] `test_run_monthly_materialization_creates_session_and_commits` — chama `run_monthly_materialization(today=date(2026, 4, 1))`, verifica entries persistidos
- [ ] `test_run_monthly_materialization_rolls_back_on_exception` — mockar `materialize_month` para levantar; verificar rollback (0 entries)
- [ ] `pytest tests/unit/expenses tests/integration/expenses` passa
- [ ] `ruff check polaris tests` passa

**Convenções**

- [ ] Service não comita (entrypoint comita)
- [ ] Helper de upsert usa `on_conflict_do_nothing` (não `do_update`) — preserva verdade histórica + status de pagamento
- [ ] Code em inglês
- [ ] Decimal para `value`

---

## Fora do Escopo

- **Registro do cron job no APScheduler** — feature [`45_alerts_scheduler`](../../state.md) (infra do scheduler) e [`49_morning_evening_jobs`](../../state.md) (registro `cron="0 1 1 * *"`)
- **Re-materialização forçada** quando o usuário pede "Recria as entries de abril" — fora; idempotência via `do_nothing` significa que re-rodar é seguro mas inerte. Caso de uso futuro: novo método `re_materialize_month(reference_month, *, force=True)` que apaga e recria
- **Materialização parcial por mês** (apenas alguns templates) — fora; só "tudo ou nada" no MVP
- **Recriação automática de entries pendentes do mês anterior** quando o cron pula (container desligado dia 1) — fora; cron rodará dia 1 do próximo mês ou usuário roda manual via CLI futura
- **Marcar entries past-due automaticamente** — fora; alerta "conta vencida" cuida disso (feature 47 catalogo)
- **Materialização de meses futuros** (preview) — fora; entries só nascem quando o mês começou
- **Tools / CLI manual** — `polaris materialize ...` fora do MVP; pode-se chamar `run_monthly_materialization()` via Python REPL para casos manuais
