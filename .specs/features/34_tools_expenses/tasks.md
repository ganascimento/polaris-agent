# Tasks — Feature 34: tools_expenses

## Antes de Começar

Leia antes de escrever qualquer linha:

- `.specs/features/34_tools_expenses/spec.md`
- `CLAUDE.md`:
  - "Em `polaris/tools/`: 1 arquivo por grupo de tool"
  - "Pydantic v2 obrigatório"; "SQLAlchemy 2.x"
  - "Service não comita; entrypoint owns UoW"
  - "Categorias validadas via `coerce_category`" (feature 28)
- `.specs/prd.md` [§5.1.1](../../prd.md#511-entrada-de-gastos-fixos--lista-mestra), [§5.1.4](../../prd.md#514-extrato-bancário), [§9.3](../../prd.md#93-pergunta-cotidiana--consulta-direta-sem-debate), [§9.6](../../prd.md#96-marcar-pagamento-via-chat--comando-conversacional-sem-arquivo), [§9.7](../../prd.md#97-correção-de-classificação--feedback-loop-pro-classificador)
- `.specs/tools.md` [§6.1](../../tools.md#61-grupo-expenses), [§4](../../tools.md#4-tratamento-de-erro), [§5](../../tools.md#5-confirmação-para-tools-write-destrutivas)
- `.specs/schema.md` — `fixed_expense_template`, `fixed_expense_entry`, `bank_transaction`, `transaction_category_cache`, `credit_card_purchase`
- `.specs/notes.md` — feature 22/24/27/28 (slice expenses, BankTransaction add, materialização, taxonomia/categoria)
- `.specs/features/33_tool_loader_dispatcher/spec.md` — contrato `Result`, registry, schema de tools, owns_session pattern
- `polaris/expenses/service.py`, `polaris/expenses/repository.py`, `polaris/expenses/domain/` — slice atual; add métodos
- `polaris/cards/repository.py` — `CreditCardInvoiceLineRepository` / `CreditCardPurchaseRepository` (consumidores em `correct_transaction_category`)
- `polaris/classification/cache.py`, `polaris/classification/taxonomy.py` (features 30, 28) — cache + `coerce_category`
- `polaris/tools/expenses.py` (stub atual)
- `polaris/tools/envelope.py` (feature 33) — `Result.from_ok`, `Result.from_fail`, `ResultCode`
- `polaris/db/engine.py` — `get_session()`

Não ler:

- Specs de features 35-39 (irmãs, escopos disjuntos)
- Specs de feature 40+/42 (já concluídas)

---

## Plano de Execução

TDD aplica — 13 tools com lógica não-trivial (resolução por descrição/id, paginação, agregação, propagação de categoria, cache update).

- **Grupo 1 — testes** (sequencial, **pausa para aprovação**): unit (schemas + service) + integration (service + tools).
- **Grupo 2 — schemas Pydantic + extensões de domínio/exceptions** (paralelo com 3): adiciona schemas e exceções; sem dep em service novo.
- **Grupo 3 — extensão de `ExpensesService` + repositories + extensão de `cards/repository`** (paralelo com 2; alinhamento final espera ambos): métodos de produção.
- **Grupo 4 — tools wiring** (sequencial após 2+3): popular `polaris/tools/expenses.py` com 13 tools usando os schemas (grupo 2) e o service estendido (grupo 3).

---

### Grupo 1 — Testes (um agente)

**Tarefa:** escrever testes — sem implementar.

1. Estrutura:
   - `tests/unit/tools/__init__.py` (vazio)
   - `tests/unit/tools/test_expenses_schemas.py` — Pydantic validators
   - `tests/unit/expenses/test_service_extensions.py` — métodos novos com repos mockados
   - `tests/integration/expenses/test_service_extensions.py` — service + SQLite
   - `tests/integration/tools/test_tools_expenses.py` — tools end-to-end (cada tool: caminho feliz + 1-2 erros)
   - `tests/integration/tools/test_correct_transaction_category.py` — 3 source_types + propagação ao template + cache

2. Cobertura conforme spec.md "Tests (unit)" e "Tests (integration)". Notas:
   - **Schemas:** carregar `BadInput()` esperando `ValidationError`; verificar mensagens informativas
   - **Service unit:** mockar `FixedExpenseEntryRepository`/`FixedExpenseTemplateRepository`/`BankTransactionRepository` com `MagicMock`; checar comportamento sem DB
   - **Service integration:** popular fixtures (templates + entries + bank_transactions) na fixture `integration_db_session`; usar `session.commit()` na fixture
   - **Tools integration:** chamar a função tool diretamente (não via LangChain bind) com input já dict — invocação real é exercitada por feature 33; aqui valida lógica
   - **`correct_transaction_category`:**
     - cenário `bank_transaction`: criar tx, chamar tool, assert `bank_transaction.category` mudou + `transaction_category_cache.upsert` rodou (assert via `select` na tabela) com `source="user_correction"`
     - cenário `credit_card_invoice_line`: criar `credit_card`, `credit_card_invoice`, `credit_card_purchase`, `credit_card_invoice_line`; chamar tool com `source_type="credit_card_invoice_line"`, `record_id=line.id`; assert `purchase.category` (não `line.category`) mudou; tool retorna `{"updated": "credit_card_purchase", ...}`
     - cenário `fixed_expense_entry` propagate=True: criar template + 3 entries (passada, atual, futura); chamar tool com a entry atual; assert template.category mudou + entries futuras (>= current_month) mudaram + entries passadas **não** mudaram
     - cenário `fixed_expense_entry` propagate=False: idem; assert só a entry específica mudou
   - **Confirmação:** `disable_expense_template` com `confirm=False` → `Result.from_fail(permission_denied, ...)`; `confirm=True` → ok

3. **Parar após criar testes.** Aguardar aprovação.

---

### Grupo 2 — Schemas + Domain (um agente, paralelo com 3, após aprovação)

**Tarefa:** entregar schemas Pydantic e exceções de domínio.

1. Criar `polaris/tools/_schemas/__init__.py` (vazio).

2. Criar `polaris/tools/_schemas/expenses.py` com cada `BaseModel`:
   ```python
   import re
   from datetime import date
   from decimal import Decimal
   from typing import Literal

   from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

   from polaris.classification.taxonomy import coerce_category
   from polaris.db.enums import ExpenseKind, SubscriptionSubcategory


   _MONTH_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")


   def _validate_category_str(value: str) -> str:
       try:
           coerce_category(value)
       except ValueError as exc:
           raise ValueError(str(exc)) from exc
       return value


   def _validate_reference_month(value: str | None) -> str | None:
       if value is None:
           return value
       if not _MONTH_RE.match(value):
           raise ValueError(f"reference_month must match YYYY-MM, got {value!r}")
       return value


   class ListExpensesInput(BaseModel):
       model_config = ConfigDict(extra="forbid")
       reference_month: str | None = None
       paid_only: bool = False
       unpaid_only: bool = False
       category: str | None = None

       _v_ref = field_validator("reference_month")(lambda c, v: _validate_reference_month(v))
       _v_cat = field_validator("category")(
           lambda c, v: _validate_category_str(v) if v is not None else v
       )

       @model_validator(mode="after")
       def _check_mutex(self) -> "ListExpensesInput":
           if self.paid_only and self.unpaid_only:
               raise ValueError("paid_only and unpaid_only are mutually exclusive")
           return self


   # ... (idem para os outros 12 inputs — modelar conforme spec.md "Schemas Pydantic")
   ```
   Cobrir todos os 13 schemas listados em spec.md. Cada um com `extra="forbid"`, validators apropriados, e `model_validator` quando há mutex/exatamente-um.

3. Estender `polaris/expenses/domain/exceptions.py`:
   ```python
   class EntryNotFoundError(Exception):
       pass


   class TemplateNotFoundError(Exception):
       pass


   class AmbiguousEntryError(Exception):
       def __init__(self, candidates: list) -> None:
           self.candidates = candidates
           super().__init__(f"ambiguous: {len(candidates)} candidates match")


   class AmbiguousTemplateError(Exception):
       def __init__(self, candidates: list) -> None:
           self.candidates = candidates
           super().__init__(f"ambiguous: {len(candidates)} templates match")
   ```
   Adicionar aos exports do `polaris/expenses/__init__.py`.

4. Validar:
   - `pytest tests/unit/tools/test_expenses_schemas.py -v` passa

---

### Grupo 3 — Service + Repository extensions (um agente, paralelo com 2, após aprovação)

**Tarefa:** estender `ExpensesService` e os repositories da slice + adicionar `update_category` em `CreditCardPurchaseRepository`.

1. Modificar `polaris/expenses/repository.py`:
   - **`FixedExpenseTemplateRepository`** — adicionar:
     - `find_by_description(description: str) -> FixedExpenseTemplate | None` (case-insensitive via `func.lower`)
     - `find_active_by_description(description: str) -> FixedExpenseTemplate | None`
     - `update_fields(template_id, *, default_value=None, due_day=None, category=None) -> FixedExpenseTemplate` (UPDATE direto via SQL)
     - `disable(template_id, *, now: datetime) -> FixedExpenseTemplate` (active=false, disabled_at=now)
   - **`FixedExpenseEntryRepository`** — adicionar:
     - `find_by_id(entry_id) -> FixedExpenseEntry | None`
     - `find_open_by_description(description, reference_month) -> list[FixedExpenseEntry]` (paid=false E description match)
     - `find_by_template_recent(template_id, *, months_back) -> list[FixedExpenseEntry]` (filtro por reference_month >= today - months_back)
     - `list_by_month(reference_month, *, paid=None, category=None) -> list[FixedExpenseEntry]`
     - `update_value(entry_id, value)`
     - `mark_paid(entry_id, *, paid_at)`
     - `update_category_for_entries_from(template_id, *, from_month, new_category)` — UPDATE em entries com `template_id == ... AND reference_month >= from_month`
   - **`BankTransactionRepository`** — adicionar:
     - `query(*, date_from, date_to, category=None, min_value=None, max_value=None, limit, offset) -> tuple[list[BankTransaction], int]`
     - `aggregate_by_category(*, date_from, date_to) -> dict[str, Decimal]` (somatório de `abs(value)` para `value < 0`)
     - `update_category(transaction_id, new_category)`

2. Modificar `polaris/cards/repository.py`:
   - **`CreditCardPurchaseRepository`** — adicionar:
     - `update_category(purchase_id, new_category)` (espelha `set_subscription_subcategory` da feature 32)
   - **`CreditCardInvoiceLineRepository`** (se não existe ainda — pode estar no `InvoiceRepository`):
     - `find_by_id(line_id) -> InvoiceLine | None` resolve `purchase_id`

3. Modificar `polaris/expenses/service.py`. Adicionar métodos públicos da spec.md "Modificar — `polaris/expenses/service.py`". Implementação canônica de cada um. Pontos críticos:
   - **`mark_paid`**:
     ```python
     def mark_paid(
         self, *, entry_id=None, description=None, reference_month=None, now
     ):
         if entry_id is not None:
             entry = self._entries.find_by_id(entry_id)
             if entry is None:
                 raise EntryNotFoundError(entry_id)
         else:
             # find by description
             ref = reference_month or now.strftime("%Y-%m")
             candidates = self._entries.find_open_by_description(description, ref)
             if len(candidates) == 0:
                 raise EntryNotFoundError(f"{description!r} in {ref}")
             if len(candidates) > 1:
                 raise AmbiguousEntryError(candidates)
             entry = candidates[0]
         entry.mark_paid(now=now)  # domain method
         self._entries.save(entry)
         return entry
     ```
   - **`correct_category`**:
     ```python
     def correct_category(
         self,
         *,
         source_type,
         record_id,
         new_category,
         propagate_to_template=True,
         now,
     ):
         coerce_category(new_category)
         if source_type == "bank_transaction":
             tx = self._bank.find_by_id(record_id)
             if tx is None:
                 raise EntryNotFoundError(record_id)
             old = tx.category
             self._bank.update_category(record_id, new_category)
             desc = tx.description
             updated_table = "bank_transaction"
             extra = {}
         elif source_type == "credit_card_invoice_line":
             from polaris.cards.repository import CreditCardInvoiceLineRepository, CreditCardPurchaseRepository
             line_repo = CreditCardInvoiceLineRepository(self._session)
             purchase_repo = CreditCardPurchaseRepository(self._session)
             line = line_repo.find_by_id(record_id)
             if line is None:
                 raise EntryNotFoundError(record_id)
             purchase = purchase_repo.find_by_id(line.purchase_id)
             old = purchase.category
             purchase_repo.update_category(line.purchase_id, new_category)
             desc = purchase.description
             updated_table = "credit_card_purchase"
             extra = {"purchase_id": line.purchase_id, "line_id": record_id}
         elif source_type == "fixed_expense_entry":
             entry = self._entries.find_by_id(record_id)
             if entry is None:
                 raise EntryNotFoundError(record_id)
             old = entry.category
             # always update the entry itself
             self._entries.update_category(record_id, new_category)
             desc = entry.description
             updated_table = "fixed_expense_entry"
             extra = {"entry_id": record_id}
             if propagate_to_template and entry.template_id:
                 self._templates.update_fields(entry.template_id, category=new_category)
                 # update future entries (incl. current month)
                 current_month = now.strftime("%Y-%m")
                 self._entries.update_category_for_entries_from(
                     entry.template_id, from_month=current_month, new_category=new_category
                 )
                 extra["template_id"] = entry.template_id
                 extra["propagated"] = True
             else:
                 extra["propagated"] = False
         else:
             raise ValueError(f"unknown source_type: {source_type!r}")

         # alimentar few-shot
         from polaris.classification.cache import normalize_description
         from polaris.classification.cache.repository import TransactionCategoryCacheRepository
         cache_repo = TransactionCategoryCacheRepository(self._session)
         cache_repo.upsert(
             description_normalized=normalize_description(desc),
             category=new_category,
             source="user_correction",
             now=now,
         )

         return {
             "old_category": old,
             "new_category": new_category,
             "updated": updated_table,
             **extra,
             "cache_updated": True,
         }
     ```
   - Para `find_transactions` e `aggregate_spend_by_category`: traduzem do schema para args do repo; aceitar `Decimal` via Pydantic já validado.

4. Validar:
   - `pytest tests/unit/expenses/test_service_extensions.py tests/integration/expenses/test_service_extensions.py -v` passa

---

### Grupo 4 — Tools wiring (um agente, sequencial após 2+3)

**Tarefa:** popular `polaris/tools/expenses.py` com as 13 tools.

1. Modificar `polaris/tools/expenses.py`:
   ```python
   from datetime import UTC, date, datetime
   from decimal import Decimal
   from typing import Any

   from langchain_core.tools import StructuredTool
   from loguru import logger

   from polaris.db.engine import get_session
   from polaris.expenses.domain.exceptions import (
       AmbiguousEntryError,
       AmbiguousTemplateError,
       EntryNotFoundError,
       TemplateNotFoundError,
   )
   from polaris.expenses.service import ExpensesService
   from polaris.tools._schemas.expenses import (
       AddExpenseTemplateInput,
       AddOneShotExpenseInput,
       CorrectTransactionCategoryInput,
       DisableExpenseTemplateInput,
       GetExpenseHistoryInput,
       GetSpendByCategoryInput,
       GetTransactionsInput,
       ListExpenseTemplatesInput,
       ListExpensesInput,
       MarkExpensePaidInput,
       UpdateExpenseTemplateInput,
       UpdateExpenseValueInput,
   )
   from polaris.tools.envelope import Result, ResultCode
   from polaris.tools.registry import ToolContext, ToolGroup, register_group


   META_TOOL_DESCRIPTION = (
       "expenses, fixed monthly bills (templates and entries), bank transactions, "
       "spend by category, mark as paid, correct categorisation"
   )


   def _entry_to_dict(entry) -> dict:
       return {
           "id": entry.id,
           "description": entry.description,
           "due_date": entry.due_date.isoformat(),
           "value": str(entry.value),
           "paid": entry.paid,
           "paid_at": entry.paid_at.isoformat() if entry.paid_at else None,
           "category": entry.category,
           "template_id": entry.template_id,
       }


   def _list_expenses(args: ListExpensesInput) -> Result:
       now = datetime.now(UTC)
       ref = args.reference_month or now.strftime("%Y-%m")
       with get_session() as session:
           try:
               service = ExpensesService(session)
               paid_filter = True if args.paid_only else (False if args.unpaid_only else None)
               entries = service.list_entries(
                   reference_month=ref, paid=paid_filter, category=args.category
               )
               session.commit()
           except Exception:
               session.rollback()
               raise
       return Result.from_ok(
           {
               "reference_month": ref,
               "entries": [_entry_to_dict(e) for e in entries],
               "total_count": len(entries),
           }
       )


   def _mark_expense_paid(args: MarkExpensePaidInput) -> Result:
       now = datetime.now(UTC)
       with get_session() as session:
           try:
               service = ExpensesService(session)
               try:
                   entry = service.mark_paid(
                       entry_id=args.entry_id,
                       description=args.description,
                       reference_month=args.reference_month,
                       now=now,
                   )
               except EntryNotFoundError as exc:
                   session.rollback()
                   return Result.from_fail(
                       ResultCode.not_found, str(exc)
                   )
               except AmbiguousEntryError as exc:
                   session.rollback()
                   candidates = [
                       {"id": c.id, "description": c.description, "value": str(c.value)}
                       for c in exc.candidates
                   ]
                   return Result.from_fail(
                       ResultCode.invalid_args,
                       "multiple matches",
                       retry_hint=f"candidates: {candidates}",
                   )
               session.commit()
           except Exception:
               session.rollback()
               raise
       return Result.from_ok(
           {
               "entry_id": entry.id,
               "description": entry.description,
               "paid_at": entry.paid_at.isoformat() if entry.paid_at else None,
           }
       )


   # ... idem para os 11 restantes (cada um: get_session, try/commit/rollback, service call, Result mapping)


   def _disable_expense_template(args: DisableExpenseTemplateInput) -> Result:
       if not args.confirm:
           # Resolve template para mensagem informativa
           with get_session() as session:
               service = ExpensesService(session)
               try:
                   template = service.resolve_template(
                       template_id=args.template_id, description=args.description
                   )
               except (TemplateNotFoundError, AmbiguousTemplateError) as exc:
                   return Result.from_fail(ResultCode.not_found, str(exc))
           return Result.from_fail(
               ResultCode.permission_denied,
               (
                   f"you are about to disable template {template.description!r} "
                   f"(default_value={template.default_value})"
               ),
               retry_hint="reply confirm to proceed",
           )
       now = datetime.now(UTC)
       with get_session() as session:
           try:
               service = ExpensesService(session)
               template = service.disable_template(
                   template_id=args.template_id,
                   description=args.description,
                   confirmed=True,
                   now=now,
               )
               session.commit()
           except Exception:
               session.rollback()
               raise
       return Result.from_ok({"template_id": template.id, "description": template.description})


   def get_tools(context: ToolContext | None = None) -> list[StructuredTool]:
       return [
           StructuredTool.from_function(
               name="list_expenses",
               description="List fixed expense entries for a reference month with optional filters.",
               func=_list_expenses,
               args_schema=ListExpensesInput,
           ),
           StructuredTool.from_function(
               name="mark_expense_paid",
               description="Mark a fixed expense entry as paid by id or description+month.",
               func=_mark_expense_paid,
               args_schema=MarkExpensePaidInput,
           ),
           # ... 11 outras
       ]


   register_group(
       ToolGroup(
           name="expenses",
           meta_tool_description=META_TOOL_DESCRIPTION,
           get_tools=get_tools,
       )
   )
   ```
   - Wrap cada handler com `with get_session()` + try/except commit/rollback (entry-point owns UoW)
   - Mapear cada exceção de domínio (`EntryNotFoundError`, `AmbiguousEntryError`, `TemplateNotFoundError`, `AmbiguousTemplateError`) para `Result.from_fail` com `ResultCode` apropriado
   - Mapear `ValueError` (de `coerce_category` ou Pydantic) para `Result.from_fail(ResultCode.invalid_args, ...)` — geralmente Pydantic já levanta antes de chegar à função; mas defensivo dentro

2. Validar:
   - `pytest tests/integration/tools/test_tools_expenses.py tests/integration/tools/test_correct_transaction_category.py -v` passa
   - `pytest` (suíte completa) passa
   - `ruff check polaris tests` passa

**Convenções obrigatórias:**

- Code em inglês
- Tools como `StructuredTool.from_function` com `args_schema` Pydantic v2
- `loguru` em logs internos; sem `print`
- Tools abrem sessão própria (`get_session()`); commit/rollback no entrypoint
- `ExpensesService` não comita
- `Decimal` em monetários — nunca `float`
- Sem migration de schema

---

## Condição de Conclusão

- Todos os critérios de aceitação do `spec.md` satisfeitos
- `pytest tests/unit/tools tests/unit/expenses tests/integration/expenses tests/integration/tools` passa
- `pytest` (suíte completa) passa
- `ruff check polaris tests` passa
- Atualizar `.specs/state.md`: `34_tools_expenses` → `concluida`
- Registrar em `.specs/notes.md`:
  - **Feature 34 — `polaris/tools/expenses.py` agora popula `get_tools(context)`** com 13 tools cobrindo PRD §9.3, §9.6, §9.7. Cada tool: schema Pydantic v2 em `polaris/tools/_schemas/expenses.py`; handler em `polaris/tools/expenses.py` que abre sessão, chama `ExpensesService`, mapeia exceções de domínio para `Result.from_fail`. **Onde aplicar:** próximas features de tools (35-39) seguem o mesmo padrão — schema separado em `_schemas/`, handler em `polaris/tools/<grupo>.py`, owns_session. Se o grupo não precisar de contexto por usuário, aceite `context` e ignore.
  - **`correct_transaction_category` consolida a regra de PRD §9.7** com 3 source_types: `bank_transaction` (update direto), `credit_card_invoice_line` (resolve `line.purchase_id` → atualiza `credit_card_purchase.category`), `fixed_expense_entry` (atualiza entry; `propagate_to_template=True` propaga ao template + entries futuras `>= current_month`, **não retroage** entries passadas). Sempre alimenta `transaction_category_cache` com `source="user_correction"` (feature 31 consome few-shot).
  - **`mark_expense_paid` resolve por `entry_id` OU `description`** — por descrição limita ao `reference_month` (default mês corrente); 0 matches → `not_found`; >1 matches → `invalid_args` com `retry_hint` listando candidatos. **Padrão reutilizável** para outras tools que aceitem identificação por descrição (features 35 com `mark_invoice_paid` se aparecer).
  - **Apenas `disable_expense_template` é destrutiva** com protocolo de confirmação (tools.md §5). Tools `mark_paid`/`update_value`/etc são reversíveis e não exigem `confirm`.
  - **`add_expense_template` não força materialização** — espera o job mensal (feature 49). Mensagem `materialization_note` no `Result.data` orienta o LLM a explicar para o usuário.
  - **`get_spend_by_category` agrega só saídas** (`bank_transaction.value < 0`) e retorna `abs()` no payload — UX-friendly. Categorias sem gastos não aparecem (sem zero-fill).
