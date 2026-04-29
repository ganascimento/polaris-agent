# Tasks — Feature 24: statement_entry_matching

## Antes de Começar

Leia antes de escrever qualquer linha:

- `.specs/features/24_statement_entry_matching/spec.md`
- `CLAUDE.md`:
  - "Slice DDD `expenses/`" — esta feature **estende** a slice introduzida pela feature 22
  - "Camadas — controller / service / domain / repository"
  - "Anti-padrões"
- `.specs/prd.md` [§5.1.4 Extrato bancário](../../prd.md#514-extrato-bancário) — fonte primária; dedup; pendente → efetivada
- `.specs/schema.md` [`bank_transaction`](../../schema.md#bank_transaction) (UNIQUE parcial em `external_id`); [`fixed_expense_entry`](../../schema.md#fixed_expense_entry) (`paid`, `paid_at`); invariantes "Bank transactions"
- `polaris/expenses/` — toda a slice atual (feature 22):
  - `polaris/expenses/domain/fixed_expense_template.py`
  - `polaris/expenses/repository.py`
  - `polaris/expenses/service.py`
  - `polaris/expenses/mapper.py`
  - `polaris/expenses/_embeddings.py` (Embedder, HashingEmbedder, cosine_similarity — reusar)
- `polaris/db/upsert.py` — `upsert_returning` com `conflict_where` (UNIQUE parcial)
- `polaris/ingestion/parsers/statement.py` (feature 21) — `ParsedTransaction`, `StatementParseResult`

Não ler:

- Spec 25 (confirmação) — consumidora
- Spec 26 (`ingestion_log`)
- Specs do bloco 1.3, 1.4

---

## Plano de Execução

TDD aplica. Slice estendida; pure functions + DB. Cinco grupos:

- **Grupo 1 — testes** (sequencial, **pausa para aprovação**): unit + integration.
- **Grupo 2 — domain** (paralelo com 3): `BankTransaction` + `FixedExpenseEntry` + exceções.
- **Grupo 3 — matcher domain service** (paralelo com 2): `statement_matcher.py` puro.
- **Grupo 4 — Mapper + Repositories** (depende de 2): estende `mapper.py` e `repository.py`.
- **Grupo 5 — Service** (depende de 2, 3, 4): estende `ExpensesService.apply_statement_parse`.

---

### Grupo 1 — Testes (um agente)

**Tarefa:** escrever testes — sem implementar.

1. Estrutura:
   - `tests/unit/expenses/test_bank_transaction_domain.py`
   - `tests/unit/expenses/test_fixed_expense_entry_domain.py`
   - `tests/unit/expenses/test_statement_matcher.py`
   - `tests/integration/expenses/test_bank_transaction_repository.py`
   - `tests/integration/expenses/test_apply_statement_parse.py`

2. Cobertura conforme spec. Para o matcher:
   ```python
   class FakeEmbedder:
       def __init__(self, mapping):
           self.mapping = mapping
       def embed(self, texts):
           return [self.mapping.get(t, [0.0] * 4096) for t in texts]
   ```

3. **Parar após criar testes.** Aguardar aprovação.

---

### Grupo 2 — Domain (um agente, paralelo com 3, após aprovação)

**Tarefa:** implementar entidades puras.

1. `polaris/expenses/domain/exceptions.py` — adicionar:
   ```python
   class InvalidBankTransactionError(Exception): pass
   class InvalidFixedExpenseEntryError(Exception): pass
   class TransactionAlreadyAssignedError(Exception): pass
   ```

2. `polaris/expenses/domain/bank_transaction.py`:
   ```python
   from dataclasses import dataclass
   from datetime import datetime
   from decimal import Decimal
   from uuid import UUID

   from polaris.expenses.domain.exceptions import (
       InvalidBankTransactionError,
       TransactionAlreadyAssignedError,
   )


   @dataclass
   class BankTransaction:
       id: UUID | None
       occurred_at: datetime
       value: Decimal
       description: str
       raw_description: str
       category: str
       external_id: str | None
       entry_id: UUID | None
       ingestion_id: UUID

       def __post_init__(self) -> None:
           if not self.description or not self.description.strip():
               raise InvalidBankTransactionError("description is required")
           self.description = self.description.strip()
           if self.value == 0:
               raise InvalidBankTransactionError("value must be non-zero")
           if self.external_id is not None:
               s = self.external_id.strip()
               self.external_id = s or None

       def is_outflow(self) -> bool:
           return self.value < 0

       def assign_to_entry(self, entry_id: UUID) -> None:
           if self.entry_id is None:
               self.entry_id = entry_id
               return
           if self.entry_id == entry_id:
               return
           raise TransactionAlreadyAssignedError(
               f"transaction already assigned to {self.entry_id}; refusing reassign to {entry_id}"
           )

       def update_status(self, *, value: Decimal | None = None, description: str | None = None) -> bool:
           changed = False
           if value is not None and value != self.value:
               self.value = value
               changed = True
           if description is not None:
               d = description.strip()
               if d and d != self.description:
                   self.description = d
                   changed = True
           return changed
   ```

3. `polaris/expenses/domain/fixed_expense_entry.py`:
   ```python
   import re
   from dataclasses import dataclass
   from datetime import date, datetime
   from decimal import Decimal
   from uuid import UUID

   from polaris.expenses.domain.exceptions import InvalidFixedExpenseEntryError


   _YM_RE = re.compile(r"^\d{4}-\d{2}$")


   @dataclass
   class FixedExpenseEntry:
       id: UUID | None
       template_id: UUID | None
       reference_month: str
       description: str
       category: str
       due_date: date
       value: Decimal
       paid: bool
       paid_at: datetime | None

       def __post_init__(self) -> None:
           if not self.description or not self.description.strip():
               raise InvalidFixedExpenseEntryError("description is required")
           self.description = self.description.strip()
           if self.value <= 0:
               raise InvalidFixedExpenseEntryError(f"value must be positive, got {self.value}")
           if not _YM_RE.match(self.reference_month):
               raise InvalidFixedExpenseEntryError(f"reference_month must be YYYY-MM, got {self.reference_month!r}")

       def mark_paid(self, at: datetime) -> bool:
           if self.paid:
               return False
           self.paid = True
           self.paid_at = at
           return True

       def unmark(self) -> None:
           if not self.paid:
               raise InvalidFixedExpenseEntryError("entry is not paid; cannot unmark")
           self.paid = False
           self.paid_at = None
   ```

**Validação:** `pytest tests/unit/expenses/test_bank_transaction_domain.py tests/unit/expenses/test_fixed_expense_entry_domain.py` passa.

---

### Grupo 3 — Statement matcher (um agente, paralelo com 2, após aprovação)

**Tarefa:** implementar `polaris/expenses/domain/services/statement_matcher.py`.

1. `polaris/expenses/domain/services/statement_matcher.py`:
   ```python
   from dataclasses import dataclass, field
   from datetime import datetime, timedelta
   from decimal import Decimal
   from typing import Literal, Protocol

   from polaris.expenses.domain.bank_transaction import BankTransaction
   from polaris.expenses.domain.fixed_expense_entry import FixedExpenseEntry


   class Embedder(Protocol):
       def embed(self, texts: list[str]) -> list[list[float]]: ...


   @dataclass
   class _MatcherParsedTx:
       """Narrow shape of ParsedTransaction used by the matcher."""
       occurred_at: datetime
       value: Decimal
       description: str
       raw_description: str
       external_id: str | None
       pending: bool


   @dataclass
   class StatementMatchDecision:
       action: Literal["new_transaction", "update_pending", "duplicate", "ambiguous_match"]
       parsed_tx: _MatcherParsedTx
       existing_tx: BankTransaction | None = None
       entry_match: FixedExpenseEntry | None = None
       entry_candidates: list[FixedExpenseEntry] = field(default_factory=list)
       similarity_score: float | None = None


   def plan_statement(
       *, parsed: list[_MatcherParsedTx],
       existing_transactions: list[BankTransaction],
       open_entries: list[FixedExpenseEntry],
       embedder: Embedder,
       day_window: int = 5,
       sim_threshold: float = 0.70,
       ambiguous_threshold: float = 0.55,
   ) -> list[StatementMatchDecision]:
       from polaris.expenses._embeddings import cosine_similarity

       by_ext_id = {tx.external_id: tx for tx in existing_transactions if tx.external_id}
       by_natural = {
           (tx.occurred_at, tx.value, tx.description.lower()): tx for tx in existing_transactions
       }
       matched_entry_ids: set = set()
       decisions: list[StatementMatchDecision] = []

       for ptx in parsed:
           # --- Dedup ---
           dup_action: Literal["duplicate", "update_pending", "new_transaction"] = "new_transaction"
           existing: BankTransaction | None = None
           if ptx.external_id is not None:
               existing = by_ext_id.get(ptx.external_id)
               if existing is not None:
                   identical = (
                       existing.value == ptx.value
                       and existing.description.lower() == ptx.description.lower()
                       and existing.occurred_at == ptx.occurred_at
                   )
                   dup_action = "duplicate" if identical else "update_pending"
           if dup_action == "new_transaction" and ptx.external_id is None:
               existing = by_natural.get((ptx.occurred_at, ptx.value, ptx.description.lower()))
               if existing is not None:
                   dup_action = "duplicate"

           # --- Match to entry (only outflows; only new or update_pending) ---
           entry_match: FixedExpenseEntry | None = None
           entry_candidates: list[FixedExpenseEntry] = []
           sim: float | None = None
           if dup_action != "duplicate" and ptx.value < 0:
               abs_v = abs(ptx.value)
               window_start = ptx.occurred_at.date() - timedelta(days=day_window)
               window_end = ptx.occurred_at.date() + timedelta(days=day_window)
               candidates = [
                   e for e in open_entries
                   if e.id not in matched_entry_ids
                   and e.value == abs_v
                   and window_start <= e.due_date <= window_end
               ]
               if len(candidates) == 1:
                   entry_match = candidates[0]
                   matched_entry_ids.add(entry_match.id)
               elif len(candidates) >= 2:
                   texts = [ptx.description] + [e.description for e in candidates]
                   vecs = embedder.embed(texts)
                   sims = sorted(
                       ((cosine_similarity(vecs[0], v), e) for v, e in zip(vecs[1:], candidates)),
                       key=lambda p: p[0], reverse=True,
                   )
                   top_sim, top_e = sims[0]
                   second_sim = sims[1][0] if len(sims) > 1 else 0.0
                   if top_sim >= sim_threshold and (top_sim - second_sim) >= 0.05:
                       entry_match = top_e
                       matched_entry_ids.add(entry_match.id)
                       sim = top_sim
                   elif top_sim >= ambiguous_threshold:
                       entry_candidates = [e for s, e in sims if s >= ambiguous_threshold]
                       sim = top_sim
                       # action stays new_transaction/update_pending; emit pending question elsewhere

           if entry_candidates:
               action: Literal["new_transaction", "update_pending", "duplicate", "ambiguous_match"] = "ambiguous_match"
           else:
               action = dup_action

           decisions.append(StatementMatchDecision(
               action=action, parsed_tx=ptx,
               existing_tx=existing, entry_match=entry_match,
               entry_candidates=entry_candidates, similarity_score=sim,
           ))

       return decisions
   ```

**Nota crítica:** quando `action == "ambiguous_match"`, `dup_action` (`new_transaction` vs. `update_pending`) é "comido" pelo `ambiguous_match`. Isso é uma simplificação intencional — o handler/feature 25 vai pedir confirmação e a transação fica "no limbo". Documentar em notes.

**Validação:** `pytest tests/unit/expenses/test_statement_matcher.py` passa.

---

### Grupo 4 — Mapper + Repositories (um agente, depende de 2)

**Tarefa:** estender `polaris/expenses/mapper.py` e `polaris/expenses/repository.py`.

1. Estender `polaris/expenses/mapper.py`:
   ```python
   from polaris.db.models.bank_transaction import BankTransactionModel
   from polaris.db.models.fixed_expense_entry import FixedExpenseEntryModel
   from polaris.expenses.domain.bank_transaction import BankTransaction
   from polaris.expenses.domain.fixed_expense_entry import FixedExpenseEntry


   class BankTransactionMapper(Mapper[BankTransactionModel, BankTransaction]):
       model_cls = BankTransactionModel
       entity_cls = BankTransaction


   class FixedExpenseEntryMapper(Mapper[FixedExpenseEntryModel, FixedExpenseEntry]):
       model_cls = FixedExpenseEntryModel
       entity_cls = FixedExpenseEntry
   ```

2. Estender `polaris/expenses/repository.py`:
   ```python
   from datetime import date, datetime
   from sqlalchemy import select, text

   from polaris.db.models.bank_transaction import BankTransactionModel
   from polaris.db.models.fixed_expense_entry import FixedExpenseEntryModel
   from polaris.db.upsert import upsert_returning
   from polaris.expenses.mapper import BankTransactionMapper, FixedExpenseEntryMapper
   from polaris.expenses.domain.bank_transaction import BankTransaction
   from polaris.expenses.domain.fixed_expense_entry import FixedExpenseEntry


   class BankTransactionRepository:
       def __init__(self, session: Session) -> None:
           self.session = session
           self.mapper = BankTransactionMapper()

       def list_for_dedup_window(self, *, since: datetime, until: datetime) -> list[BankTransaction]:
           rows = self.session.execute(
               select(BankTransactionModel).where(
                   BankTransactionModel.occurred_at.between(since, until)
               )
           ).scalars().all()
           return [self.mapper.to_entity(r) for r in rows]

       def find_by_external_id(self, ext: str) -> BankTransaction | None:
           row = self.session.execute(
               select(BankTransactionModel).where(BankTransactionModel.external_id == ext)
           ).scalar_one_or_none()
           return self.mapper.to_entity(row) if row else None

       def upsert(self, tx: BankTransaction) -> BankTransaction:
           values = self.mapper.entity_to_columns(tx)
           if tx.external_id is None:
               # plain insert; dedup handled by planner
               row = BankTransactionModel(**values)
               self.session.add(row)
               self.session.flush()
               return self.mapper.to_entity(row)
           result = upsert_returning(
               self.session, BankTransactionModel,
               conflict_target=[BankTransactionModel.external_id],
               conflict_where=text("external_id IS NOT NULL"),
               values=values,
           )
           return self.mapper.to_entity(result)

       def save(self, tx: BankTransaction) -> BankTransaction:
           if tx.id is None:
               return self.upsert(tx)
           row = self.session.get(BankTransactionModel, tx.id)
           if row is None:
               return self.upsert(tx)
           self.mapper.to_model(tx, row=row)
           self.session.flush()
           return self.mapper.to_entity(row)


   class FixedExpenseEntryRepository:
       def __init__(self, session: Session) -> None:
           self.session = session
           self.mapper = FixedExpenseEntryMapper()

       def list_open_within(self, *, since: date, until: date) -> list[FixedExpenseEntry]:
           rows = self.session.execute(
               select(FixedExpenseEntryModel).where(
                   FixedExpenseEntryModel.paid.is_(False),
                   FixedExpenseEntryModel.due_date.between(since, until),
               )
           ).scalars().all()
           return [self.mapper.to_entity(r) for r in rows]

       def find_by_id(self, id_) -> FixedExpenseEntry | None:
           row = self.session.get(FixedExpenseEntryModel, id_)
           return self.mapper.to_entity(row) if row else None

       def save(self, entry: FixedExpenseEntry) -> FixedExpenseEntry:
           if entry.id is None:
               raise ValueError("FixedExpenseEntryRepository.save requires entry.id")
           row = self.session.get(FixedExpenseEntryModel, entry.id)
           if row is None:
               raise ValueError(f"entry {entry.id} not found")
           self.mapper.to_model(entry, row=row)
           self.session.flush()
           return self.mapper.to_entity(row)
   ```

3. Validar:
   - `pytest tests/integration/expenses/test_bank_transaction_repository.py` passa

---

### Grupo 5 — Service (um agente, depende de 2, 3, 4)

**Tarefa:** estender `ExpensesService` com `apply_statement_parse`.

1. `polaris/expenses/service.py` — adicionar:
   ```python
   from datetime import datetime, timedelta, timezone
   from typing import Literal
   from uuid import UUID

   from loguru import logger

   from polaris.expenses.domain.bank_transaction import BankTransaction
   from polaris.expenses.domain.fixed_expense_entry import FixedExpenseEntry
   from polaris.expenses.domain.services.statement_matcher import (
       _MatcherParsedTx,
       plan_statement,
   )
   from polaris.expenses.repository import (
       BankTransactionRepository,
       FixedExpenseEntryRepository,
   )
   from polaris.ingestion.parsers.statement import (
       ParsedTransaction,
       StatementParseResult,
   )


   @dataclass
   class StatementPendingQuestion:
       kind: Literal["ambiguous_match"]
       parsed_tx: ParsedTransaction
       entry_candidates: list[FixedExpenseEntry] = field(default_factory=list)


   @dataclass
   class StatementApplyResult:
       created_transactions: list[BankTransaction] = field(default_factory=list)
       updated_transactions: list[BankTransaction] = field(default_factory=list)
       duplicates: int = 0
       entries_marked_paid: list[FixedExpenseEntry] = field(default_factory=list)
       pending_questions: list[StatementPendingQuestion] = field(default_factory=list)


   class ExpensesService:
       # ... already has apply_spreadsheet_delta from feature 22

       # extend __init__ para incluir os novos repos
       def __init__(self, session: Session, embedder: Embedder | None = None) -> None:
           self.session = session
           self.template_repo = FixedExpenseTemplateRepository(session)
           self.bank_tx_repo = BankTransactionRepository(session)
           self.entry_repo = FixedExpenseEntryRepository(session)
           self.embedder = embedder or HashingEmbedder()

       def apply_statement_parse(
           self, parse: StatementParseResult, *,
           ingestion_id: UUID, now: datetime | None = None,
       ) -> StatementApplyResult:
           result = StatementApplyResult()
           if not parse.transactions:
               return result
           now = now or datetime.now(timezone.utc)

           occurred_dates = [t.occurred_at for t in parse.transactions]
           min_dt = min(occurred_dates) - timedelta(days=1)
           max_dt = max(occurred_dates) + timedelta(days=1)
           existing = self.bank_tx_repo.list_for_dedup_window(since=min_dt, until=max_dt)
           open_entries = self.entry_repo.list_open_within(
               since=min_dt.date() - timedelta(days=5),
               until=max_dt.date() + timedelta(days=5),
           )
           narrow = [
               _MatcherParsedTx(
                   occurred_at=t.occurred_at, value=t.value,
                   description=t.description, raw_description=t.raw_description,
                   external_id=t.external_id, pending=t.pending,
               ) for t in parse.transactions
           ]
           decisions = plan_statement(
               parsed=narrow, existing_transactions=existing,
               open_entries=open_entries, embedder=self.embedder,
           )

           parsed_by_idx = list(parse.transactions)
           for d, parsed_tx in zip(decisions, parsed_by_idx):
               if d.action == "duplicate":
                   result.duplicates += 1
                   continue
               if d.action == "update_pending":
                   tx = d.existing_tx
                   tx.update_status(value=d.parsed_tx.value, description=d.parsed_tx.description)
                   if d.entry_match is not None:
                       tx.assign_to_entry(d.entry_match.id)
                       if d.entry_match.mark_paid(now):
                           saved_entry = self.entry_repo.save(d.entry_match)
                           result.entries_marked_paid.append(saved_entry)
                   saved = self.bank_tx_repo.save(tx)
                   result.updated_transactions.append(saved)
                   continue
               # new_transaction or ambiguous_match → create
               tx = BankTransaction(
                   id=None, occurred_at=d.parsed_tx.occurred_at, value=d.parsed_tx.value,
                   description=d.parsed_tx.description, raw_description=d.parsed_tx.raw_description,
                   category="other", external_id=d.parsed_tx.external_id,
                   entry_id=None, ingestion_id=ingestion_id,
               )
               if d.action == "ambiguous_match":
                   result.pending_questions.append(StatementPendingQuestion(
                       kind="ambiguous_match", parsed_tx=parsed_tx,
                       entry_candidates=d.entry_candidates,
                   ))
                   saved = self.bank_tx_repo.upsert(tx)
                   result.created_transactions.append(saved)
                   continue
               # plain new_transaction
               if d.entry_match is not None:
                   tx.assign_to_entry(d.entry_match.id)
                   if d.entry_match.mark_paid(now):
                       saved_entry = self.entry_repo.save(d.entry_match)
                       result.entries_marked_paid.append(saved_entry)
               saved = self.bank_tx_repo.upsert(tx)
               result.created_transactions.append(saved)

           logger.info(
               "apply_statement: created={} updated={} duplicates={} entries_paid={} pending={}",
               len(result.created_transactions), len(result.updated_transactions),
               result.duplicates, len(result.entries_marked_paid),
               len(result.pending_questions),
           )
           return result
   ```

2. `polaris/expenses/__init__.py` — re-exportar `BankTransaction`, `FixedExpenseEntry`, `BankTransactionRepository`, `FixedExpenseEntryRepository`, `StatementApplyResult`, `StatementPendingQuestion`.

3. Validar:
   - `pytest tests/unit/expenses tests/integration/expenses` passa
   - `pytest` (suíte completa) passa
   - `ruff check polaris tests` passa

**Convenções obrigatórias:**

- Service não comita
- Service não importa `Model`
- Domain puro
- Reusa `HashingEmbedder` da feature 22

---

## Condição de Conclusão

- Todos os critérios de aceitação do `spec.md` satisfeitos.
- `pytest tests/unit/expenses tests/integration/expenses` passa.
- `pytest` (suíte completa) passa.
- `ruff check polaris tests` passa.
- Atualizar `.specs/state.md`: `24_statement_entry_matching` → `concluida`.
- Registrar em `.specs/notes.md`:
  - **Janela de match `±5 dias`** entre `occurred_at` e `due_date` é decisão default (PRD não fixa). Se relatos de match perdido aparecerem, considerar 7 ou 10 dias.
  - **`ambiguous_match` "come" o `update_pending`** — quando uma transação ambígua casa potencialmente com várias entries E também é update de pendente, o action vira só `ambiguous_match` e a transação é criada nova. Caso degenerado raríssimo; documentado para diagnose futura
  - **Match exclusivo dentro da execução** — `matched_entry_ids` set no planner. Re-execuções (idempotência via dedup) preservam o invariante.
  - **`mark_paid` é idempotente** — usuário pode ter marcado manual antes do extrato chegar; não é erro
  - **Sem matching de pagamento de fatura → `credit_card_purchase`** — fora do MVP. Análise virá via `tools_forecasts`
