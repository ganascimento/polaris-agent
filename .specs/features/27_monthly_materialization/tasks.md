# Tasks — Feature 27: monthly_materialization

## Antes de Começar

Leia antes de escrever qualquer linha:

- `.specs/features/27_monthly_materialization/spec.md`
- `CLAUDE.md`:
  - "Slice DDD: `expenses/` ‡" — esta feature **estende** a slice
  - "Upsert é regra"
  - "Camadas — controller (`scheduler/jobs/`), service, domain, repository"
- `.specs/prd.md` [§5.1.2 Ciclo mensal — materialização automática](../../prd.md#512-ciclo-mensal--materialização-automática) — fonte primária; idempotência; verdade histórica
- `.specs/schema.md` invariantes "Templates e entries"; UNIQUE `(template_id, reference_month) WHERE template_id IS NOT NULL`; "Padrão de persistência por chave única"
- `polaris/expenses/` — slice atual após features 22 e 24:
  - `domain/fixed_expense_template.py`
  - `domain/fixed_expense_entry.py`
  - `repository.py` (`FixedExpenseTemplateRepository`, `FixedExpenseEntryRepository`)
  - `service.py` (`ExpensesService.apply_spreadsheet_delta`, `apply_statement_parse`)
- `polaris/db/upsert.py` — verificar se `upsert` aceita `do_nothing` ou se precisa criar variante. Se não aceita, precisamos adicionar OU usar SQLAlchemy direto

Não ler:

- Spec 49 (cron registration) — consumidora
- Specs do bloco 1.6 (alertas)

---

## Plano de Execução

TDD aplica. Lógica determinística pura + 1 método de service + 1 cron job stub. Três grupos:

- **Grupo 1 — testes** (sequencial, **pausa para aprovação**): unit + integration.
- **Grupo 2 — `_dates.py` + repository.upsert_or_skip** (paralelo com 3): puros + DB.
- **Grupo 3 — `materialize_month` + cron stub** (depende de 2): service + scheduler stub.

---

### Grupo 1 — Testes (um agente)

**Tarefa:** escrever testes — sem implementar.

1. Estrutura:
   - `tests/unit/expenses/test_dates.py`
   - `tests/integration/expenses/test_materialize_month.py`
   - `tests/integration/expenses/test_run_monthly_materialization.py`

2. Cobertura conforme spec.

3. **Parar após criar testes.** Aguardar aprovação.

---

### Grupo 2 — `_dates.py` + `upsert_or_skip` (um agente, paralelo com 3, após aprovação)

**Tarefa:** implementar helpers puros e o método de upsert no repositório.

1. `polaris/expenses/_dates.py`:
   ```python
   import calendar
   import re
   from datetime import date


   _YM_RE = re.compile(r"^(\d{4})-(\d{2})$")


   def parse_year_month(reference_month: str) -> tuple[int, int]:
       m = _YM_RE.match(reference_month)
       if not m:
           raise ValueError(f"reference_month must be YYYY-MM, got {reference_month!r}")
       year, month = int(m.group(1)), int(m.group(2))
       if not 1 <= month <= 12:
           raise ValueError(f"month must be 1..12, got {month}")
       return year, month


   def due_date_for_month(reference_month: str, due_day: int) -> date:
       if not 1 <= due_day <= 31:
           raise ValueError(f"due_day must be 1..31, got {due_day}")
       year, month = parse_year_month(reference_month)
       last_day = calendar.monthrange(year, month)[1]
       day = min(due_day, last_day)
       return date(year, month, day)
   ```

2. Verificar `polaris/db/upsert.py`. Se já tem suporte para `do_nothing`, usar; senão, adicionar:
   ```python
   from sqlalchemy.dialects.sqlite import insert as sqlite_insert


   def upsert_or_skip(
       session: Session, model_cls, *, conflict_target, values: dict, conflict_where=None,
   ):
       """Insert; on conflict, do nothing. Returns the row (existing or new)."""
       stmt = sqlite_insert(model_cls).values(**values)
       kwargs = {"index_elements": conflict_target}
       if conflict_where is not None:
           kwargs["index_where"] = conflict_where
       stmt = stmt.on_conflict_do_nothing(**kwargs)
       session.execute(stmt)
       session.flush()
       # Re-read to return the row (existing or new)
       # Caller uses the unique key to fetch
       return None  # caller fetches manually after
   ```
   **Decisão alternativa (mais simples)**: implementar lógica direto no repository — query existing por `(template_id, reference_month)`; se existir, retorna; senão, insert. Trade-off: 1 query a mais; ganha simplicidade e portabilidade. **Adotar essa**.

3. Estender `polaris/expenses/repository.py` (`FixedExpenseEntryRepository` da feature 24):
   ```python
   from sqlalchemy import select


   class FixedExpenseEntryRepository:
       # ... métodos existentes (list_open_within, find_by_id, save)

       def find_by_template_and_month(
           self, template_id, reference_month: str,
       ) -> FixedExpenseEntry | None:
           row = self.session.execute(
               select(FixedExpenseEntryModel).where(
                   FixedExpenseEntryModel.template_id == template_id,
                   FixedExpenseEntryModel.reference_month == reference_month,
               )
           ).scalar_one_or_none()
           return self.mapper.to_entity(row) if row else None

       def upsert_or_skip(self, entry: FixedExpenseEntry) -> tuple[FixedExpenseEntry, bool]:
           """Returns (entity, was_inserted). On conflict, returns existing without modification."""
           if entry.template_id is None:
               raise ValueError("upsert_or_skip requires template_id (use save() for one-shot entries)")
           existing = self.find_by_template_and_month(entry.template_id, entry.reference_month)
           if existing is not None:
               return existing, False
           values = self.mapper.entity_to_columns(entry)
           row = FixedExpenseEntryModel(**values)
           self.session.add(row)
           self.session.flush()
           return self.mapper.to_entity(row), True

       def list_for_reference_month(self, reference_month: str) -> list[FixedExpenseEntry]:
           rows = self.session.execute(
               select(FixedExpenseEntryModel).where(
                   FixedExpenseEntryModel.reference_month == reference_month
               )
           ).scalars().all()
           return [self.mapper.to_entity(r) for r in rows]
   ```

4. Validar:
   - `pytest tests/unit/expenses/test_dates.py` passa

---

### Grupo 3 — `materialize_month` + cron stub (um agente, depende de 2)

**Tarefa:** implementar o método de service e o stub do cron job.

1. Estender `polaris/expenses/service.py`:
   ```python
   from dataclasses import dataclass, field
   from datetime import datetime, timezone

   from polaris.expenses._dates import due_date_for_month
   from polaris.expenses.domain.fixed_expense_entry import FixedExpenseEntry
   from polaris.expenses.repository import FixedExpenseEntryRepository


   @dataclass
   class MaterializationResult:
       reference_month: str
       created: list[FixedExpenseEntry] = field(default_factory=list)
       skipped_existing: int = 0
       skipped_inactive: int = 0


   class ExpensesService:
       # ... métodos existentes

       def __init__(self, session: Session, embedder: Embedder | None = None) -> None:
           self.session = session
           self.template_repo = FixedExpenseTemplateRepository(session)
           self.bank_tx_repo = BankTransactionRepository(session)
           self.entry_repo = FixedExpenseEntryRepository(session)
           self.embedder = embedder or HashingEmbedder()

       def materialize_month(
           self, reference_month: str, *, now: datetime | None = None,
       ) -> MaterializationResult:
           # Validate reference_month early
           from polaris.expenses._dates import parse_year_month
           parse_year_month(reference_month)

           result = MaterializationResult(reference_month=reference_month)
           all_templates = self.template_repo.list_all()
           active = [t for t in all_templates if t.active]
           result.skipped_inactive = len(all_templates) - len(active)

           logger.info(
               "materialize_month: starting for {} ({} active templates, {} inactive)",
               reference_month, len(active), result.skipped_inactive,
           )

           for tpl in active:
               try:
                   due_d = due_date_for_month(reference_month, tpl.due_day)
               except ValueError as exc:
                   logger.warning("materialize_month: skipping template {} due to {}", tpl.description, exc)
                   continue
               entry = FixedExpenseEntry(
                   id=None,
                   template_id=tpl.id,
                   reference_month=reference_month,
                   description=tpl.description,
                   category=tpl.category,
                   due_date=due_d,
                   value=tpl.default_value,
                   paid=False,
                   paid_at=None,
               )
               saved, inserted = self.entry_repo.upsert_or_skip(entry)
               if inserted:
                   result.created.append(saved)
               else:
                   result.skipped_existing += 1

           logger.info(
               "materialize_month: completed for {} (created={}, skipped_existing={}, skipped_inactive={})",
               reference_month, len(result.created), result.skipped_existing, result.skipped_inactive,
           )
           return result
   ```

2. Re-exportar `MaterializationResult` em `polaris/expenses/__init__.py`.

3. `polaris/scheduler/__init__.py` (criar se não existe; vazio).

4. `polaris/scheduler/jobs/__init__.py` (criar se não existe; vazio).

5. `polaris/scheduler/jobs/monthly_materialization.py`:
   ```python
   from datetime import date

   from loguru import logger

   from polaris.db.engine import get_session
   from polaris.expenses import ExpensesService


   def run_monthly_materialization(*, today: date | None = None) -> None:
       """Materialize fixed_expense_template into fixed_expense_entry for the given month.

       Default: today's month. Idempotent — re-running is a no-op.

       Cron registration: feature 49 (`@scheduled(cron="0 1 1 * *")`).
       """
       today = today or date.today()
       reference_month = f"{today.year:04d}-{today.month:02d}"
       logger.info("run_monthly_materialization: invoking for {}", reference_month)
       with get_session() as session:
           try:
               result = ExpensesService(session).materialize_month(reference_month)
               session.commit()
               logger.info(
                   "run_monthly_materialization: success for {} (created={})",
                   reference_month, len(result.created),
               )
           except Exception:
               session.rollback()
               logger.exception("run_monthly_materialization: failed for {}", reference_month)
               raise
   ```

6. Validar:
   - `pytest tests/integration/expenses/test_materialize_month.py tests/integration/expenses/test_run_monthly_materialization.py -v` passa
   - `pytest` (suíte completa) passa
   - `ruff check polaris tests` passa

**Convenções obrigatórias:**

- Service não comita; entrypoint comita ou rollback (cron job é entrypoint)
- `materialize_month` é idempotente via `upsert_or_skip` (DO NOTHING semantics)
- `due_date_for_month` é função pura

---

## Condição de Conclusão

- Todos os critérios de aceitação do `spec.md` satisfeitos.
- `pytest tests/unit/expenses/test_dates.py tests/integration/expenses/test_materialize_month.py tests/integration/expenses/test_run_monthly_materialization.py` passa.
- `pytest` (suíte completa) passa.
- `ruff check polaris tests` passa.
- Atualizar `.specs/state.md`: `27_monthly_materialization` → `concluida`. Bloco 1.2 inteiro fechado.
- Registrar em `.specs/notes.md`:
  - **`upsert_or_skip` por SELECT-then-INSERT** — preservou simplicidade vs. SQLite `ON CONFLICT DO NOTHING` direto. Custo: 2 queries em vez de 1; ganho: portabilidade e clareza
  - **`due_date` clamping** para meses curtos (fevereiro) é definitivo: `due_day=31` em fevereiro vira último dia do mês. Documentado para que features de alerta de "conta vencida hoje" saibam interpretar
  - **Cron stub em `polaris/scheduler/jobs/monthly_materialization.py`** — função `run_monthly_materialization()` é entrypoint pronto para feature 49 registrar via `@scheduled(cron="0 1 1 * *")`. Não toca APScheduler aqui (dependência ainda não instalada)
  - **`paid=True` preservado em re-run** — DO NOTHING não sobrescreve. Cobre o caso "usuário marcou pago manualmente antes do dia 1" (improvável mas válido)
