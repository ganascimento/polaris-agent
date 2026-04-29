# Tasks — Feature 22: delta_sync_spreadsheet

## Antes de Começar

Leia antes de escrever qualquer linha:

- `.specs/features/22_delta_sync_spreadsheet/spec.md`
- `CLAUDE.md`:
  - "Estrutura de pastas / `expenses/` ‡" — esta feature **introduz** a slice
  - "Layout interno de uma slice (DDD)"
  - "Camadas — controller / service / domain / repository"
  - "Convenções de nomenclatura"
  - "Anti-padrões — não fazer"
  - "Mapper.to_model preserva relationships ao atualizar"
  - "Slice DDD exemplar: `polaris/cards/`" — copiar o template
- `.specs/prd.md` [§5.1.1 Entrada de gastos fixos](../../prd.md#511-entrada-de-gastos-fixos--lista-mestra) — fonte primária; carga delta com embeddings, ambíguo → pergunta
- `.specs/schema.md` [`fixed_expense_template`](../../schema.md#fixed_expense_template); seção "Carga delta de planilha"; "Padrão de persistência por chave única"
- `.specs/notes.md`: "Slice DDD exemplar: `polaris/cards/`", "Mapper.to_model preserva relationships", "Upsert batch exige chaves uniformes"
- `polaris/cards/` (slice exemplar) — **copiar layout**:
  - `polaris/cards/domain/invoice.py` (aggregate)
  - `polaris/cards/domain/exceptions.py`
  - `polaris/cards/repository.py` (`InvoiceRepository`)
  - `polaris/cards/service.py` (`CardsService`)
  - `polaris/cards/mapper.py` (`InvoiceMapper`)
- `polaris/db/mapper.py` (`Mapper` genérico)
- `polaris/db/upsert.py` (`upsert`, `upsert_returning`)
- `polaris/db/models/fixed_expense_template.py` — confirmar campos
- `polaris/db/enums.py` — confirmar enums existentes
- `polaris/ingestion/parsers/spreadsheet.py` (feature 19) — `ParsedFixedExpenseRow`, `SpreadsheetParseResult`

Não ler:

- Spec 25 (confirmação inline) — consumidora
- Spec 27 (materialização) — usa a slice depois
- Specs do bloco 1.3 (classificação)
- Specs do bloco 1.4 (tools)

---

## Plano de Execução

TDD aplica. Slice DDD nova; vários arquivos pequenos. Cinco grupos:

- **Grupo 1 — testes** (sequencial, **pausa para aprovação**): unit + integration tests cobrindo todo o spec.
- **Grupo 2 — domain puro** (paralelo com 3): `polaris/expenses/domain/`. Sem DB, sem framework. Inclui aggregate, exceções, planner.
- **Grupo 3 — embeddings** (paralelo com 2): `polaris/expenses/_embeddings.py` com `HashingEmbedder`, `cosine_similarity`. Sem DB.
- **Grupo 4 — Mapper + Repository** (depende de Grupo 2): `polaris/expenses/mapper.py` + `polaris/expenses/repository.py`. Toca DB.
- **Grupo 5 — Service** (depende de 2, 3, 4): `polaris/expenses/service.py`. Integra tudo.

---

### Grupo 1 — Testes (um agente)

**Tarefa:** escrever testes — sem implementar.

1. Estrutura:
   - `tests/unit/expenses/__init__.py`
   - `tests/unit/expenses/test_fixed_expense_template_domain.py` (smoke import + métodos do aggregate + post_init)
   - `tests/unit/expenses/test_delta_sync_planner.py` (planner com embedder mock)
   - `tests/unit/expenses/test_embeddings.py` (HashingEmbedder + cosine_similarity)
   - `tests/integration/expenses/__init__.py`
   - `tests/integration/expenses/test_repository.py` (Mapper + repo + upsert via SQLite efêmero)
   - `tests/integration/expenses/test_delta_sync.py` (service end-to-end)

2. `tests/unit/expenses/test_fixed_expense_template_domain.py`:
   ```python
   from datetime import datetime, UTC
   from decimal import Decimal
   from uuid import uuid4

   import pytest

   from polaris.db.enums import ExpenseKind
   from polaris.expenses.domain.fixed_expense_template import FixedExpenseTemplate
   from polaris.expenses.domain.exceptions import (
       InvalidTemplateError,
       TemplateAlreadyActiveError,
       TemplateAlreadyDisabledError,
   )


   def _make(**overrides) -> FixedExpenseTemplate:
       defaults = dict(
           id=None, description="Aluguel", category="other",
           due_day=10, default_value=Decimal("2500"),
           kind=ExpenseKind.recurring, subscription_subcategory=None,
           commitment_id=None, active=True, created_at=None, disabled_at=None, ingestion_id=None,
       )
       defaults.update(overrides)
       return FixedExpenseTemplate(**defaults)


   class TestPostInit:
       def test_rejects_empty_description(self):
           with pytest.raises(InvalidTemplateError, match="description"):
               _make(description="   ")
       def test_rejects_due_day_zero(self):
           with pytest.raises(InvalidTemplateError, match="due_day"):
               _make(due_day=0)
       def test_rejects_due_day_above_31(self):
           with pytest.raises(InvalidTemplateError, match="due_day"):
               _make(due_day=32)
       def test_rejects_zero_value(self):
           with pytest.raises(InvalidTemplateError, match="value"):
               _make(default_value=Decimal("0"))
       def test_rejects_negative_value(self):
           with pytest.raises(InvalidTemplateError, match="value"):
               _make(default_value=Decimal("-100"))
       def test_long_term_requires_commitment_id(self):
           with pytest.raises(InvalidTemplateError, match="commitment"):
               _make(kind=ExpenseKind.long_term, commitment_id=None)
       def test_long_term_with_commitment_passes(self):
           t = _make(kind=ExpenseKind.long_term, commitment_id=uuid4())
           assert t.kind is ExpenseKind.long_term


   class TestDisable:
       def test_marks_inactive(self):
           t = _make()
           now = datetime.now(UTC)
           t.disable(now)
           assert t.active is False
           assert t.disabled_at == now
       def test_already_disabled_raises(self):
           t = _make(active=False, disabled_at=datetime.now(UTC))
           with pytest.raises(TemplateAlreadyDisabledError):
               t.disable(datetime.now(UTC))


   class TestReactivate:
       def test_marks_active(self):
           t = _make(active=False, disabled_at=datetime.now(UTC))
           t.reactivate()
           assert t.active is True
           assert t.disabled_at is None
       def test_already_active_raises(self):
           t = _make(active=True)
           with pytest.raises(TemplateAlreadyActiveError):
               t.reactivate()


   class TestUpdateValue:
       def test_returns_true_on_change(self):
           t = _make(default_value=Decimal("2500"))
           assert t.update_default_value(Decimal("2700")) is True
           assert t.default_value == Decimal("2700")
       def test_returns_false_on_same(self):
           t = _make(default_value=Decimal("2500"))
           assert t.update_default_value(Decimal("2500")) is False
   ```

3. `tests/unit/expenses/test_delta_sync_planner.py`:
   - `class FakeEmbedder` que retorna vetores controlados via dict (description → vector)
   - Testes para todas as branches do planner

4. `tests/unit/expenses/test_embeddings.py`:
   - HashingEmbedder identidade, similar, diferentes
   - cosine_similarity sanidade

5. `tests/integration/expenses/test_repository.py`:
   - usar fixture `integration_db_session`
   - test_upsert_creates, test_upsert_updates_existing_by_lower_description, test_list_active_excludes_disabled, etc.

6. `tests/integration/expenses/test_delta_sync.py`:
   - usar fixture `integration_db_session`
   - cobrir cenários do spec

7. **Parar após criar testes.** Aguardar aprovação.

---

### Grupo 2 — Domain puro (um agente, paralelo com 3, após aprovação)

**Tarefa:** implementar `polaris/expenses/domain/` (aggregate + exceções + planner). Zero ORM, zero framework.

1. `polaris/db/enums.py` — adicionar (se ainda não existirem):
   ```python
   class ExpenseKind(str, Enum):
       recurring = "recurring"
       long_term = "long_term"


   class SubscriptionSubcategory(str, Enum):
       streaming = "streaming"
       gym = "gym"
       saas = "saas"
       news = "news"
       app_subscription = "app_subscription"
       other = "other"
   ```
   Verificar se `SubscriptionSubcategory` já não foi criado pela feature 03 — em caso afirmativo, não duplicar.

2. `polaris/expenses/domain/exceptions.py`:
   ```python
   class InvalidTemplateError(Exception):
       pass


   class TemplateAlreadyDisabledError(Exception):
       pass


   class TemplateAlreadyActiveError(Exception):
       pass
   ```

3. `polaris/expenses/domain/fixed_expense_template.py`:
   ```python
   from dataclasses import dataclass
   from datetime import datetime
   from decimal import Decimal
   from uuid import UUID

   from polaris.db.enums import ExpenseKind, SubscriptionSubcategory
   from polaris.expenses.domain.exceptions import (
       InvalidTemplateError,
       TemplateAlreadyActiveError,
       TemplateAlreadyDisabledError,
   )


   @dataclass
   class FixedExpenseTemplate:
       id: UUID | None
       description: str
       category: str
       due_day: int
       default_value: Decimal
       kind: ExpenseKind
       subscription_subcategory: SubscriptionSubcategory | None
       commitment_id: UUID | None
       active: bool
       created_at: datetime | None
       disabled_at: datetime | None
       ingestion_id: UUID | None

       def __post_init__(self) -> None:
           if not self.description or not self.description.strip():
               raise InvalidTemplateError("description is required")
           self.description = self.description.strip()
           if not 1 <= self.due_day <= 31:
               raise InvalidTemplateError(f"due_day must be in 1..31, got {self.due_day}")
           if self.default_value <= 0:
               raise InvalidTemplateError(f"default_value must be positive, got {self.default_value}")
           if self.kind is ExpenseKind.long_term and self.commitment_id is None:
               raise InvalidTemplateError("long_term kind requires commitment_id")

       def disable(self, now: datetime) -> None:
           if not self.active:
               raise TemplateAlreadyDisabledError(self.description)
           self.active = False
           self.disabled_at = now

       def reactivate(self) -> None:
           if self.active:
               raise TemplateAlreadyActiveError(self.description)
           self.active = True
           self.disabled_at = None

       def update_default_value(self, new: Decimal) -> bool:
           if new == self.default_value:
               return False
           self.default_value = new
           return True
   ```

4. `polaris/expenses/domain/services/__init__.py` (vazio).

5. `polaris/expenses/domain/services/delta_sync_planner.py`:
   ```python
   from dataclasses import dataclass, field
   from typing import Literal, Protocol

   from polaris.expenses.domain.fixed_expense_template import FixedExpenseTemplate


   @dataclass
   class ParsedFixedExpenseRow:
       """Mirror of polaris.ingestion.parsers.spreadsheet.ParsedFixedExpenseRow,
       narrowed to fields used by the planner. Avoids domain importing from ingestion."""
       description: str
       due_day: int
       value: "Decimal"
       raw_row: dict[str, str] = field(default_factory=dict)


   class Embedder(Protocol):
       def embed(self, texts: list[str]) -> list[list[float]]: ...


   @dataclass
   class DeltaDecision:
       action: Literal["create", "update_value", "disable", "noop", "ambiguous"]
       parsed_row: ParsedFixedExpenseRow | None = None
       existing_template: FixedExpenseTemplate | None = None
       candidates: list[FixedExpenseTemplate] = field(default_factory=list)
       similarity_score: float | None = None


   def plan_delta(
       *,
       parsed_rows: list[ParsedFixedExpenseRow],
       existing_templates: list[FixedExpenseTemplate],
       embedder: Embedder,
       fuzzy_threshold: float = 0.85,
       ambiguous_threshold: float = 0.70,
       margin: float = 0.05,
   ) -> list[DeltaDecision]:
       # 1) match exato
       by_lower = {t.description.lower(): t for t in existing_templates}
       matched_template_ids: set = set()
       decisions: list[DeltaDecision] = []
       remaining_rows: list[ParsedFixedExpenseRow] = []
       for row in parsed_rows:
           t = by_lower.get(row.description.lower())
           if t is not None:
               matched_template_ids.add(id(t))
               if not t.active:
                   decisions.append(DeltaDecision(action="noop", parsed_row=row, existing_template=t))
                   continue
               if t.default_value == row.value:
                   decisions.append(DeltaDecision(action="noop", parsed_row=row, existing_template=t))
               else:
                   decisions.append(DeltaDecision(action="update_value", parsed_row=row, existing_template=t))
           else:
               remaining_rows.append(row)

       # 2) fuzzy via embedding
       if remaining_rows and existing_templates:
           texts = [r.description for r in remaining_rows] + [t.description for t in existing_templates]
           vecs = embedder.embed(texts)
           row_vecs = vecs[:len(remaining_rows)]
           tpl_vecs = vecs[len(remaining_rows):]
           from polaris.expenses._embeddings import cosine_similarity
           for row, rvec in zip(remaining_rows, row_vecs):
               sims = sorted(
                   ((cosine_similarity(rvec, tvec), t) for tvec, t in zip(tpl_vecs, existing_templates)),
                   key=lambda p: p[0], reverse=True,
               )
               if not sims:
                   decisions.append(DeltaDecision(action="create", parsed_row=row))
                   continue
               top_sim, top_t = sims[0]
               second_sim = sims[1][0] if len(sims) > 1 else 0.0
               if top_sim >= fuzzy_threshold and (top_sim - second_sim) >= margin:
                   matched_template_ids.add(id(top_t))
                   if top_t.active and top_t.default_value == row.value:
                       decisions.append(DeltaDecision(action="noop", parsed_row=row, existing_template=top_t, similarity_score=top_sim))
                   else:
                       decisions.append(DeltaDecision(action="update_value", parsed_row=row, existing_template=top_t, similarity_score=top_sim))
               elif top_sim >= ambiguous_threshold:
                   candidates = [t for sim, t in sims if sim >= ambiguous_threshold]
                   decisions.append(DeltaDecision(action="ambiguous", parsed_row=row, candidates=candidates, similarity_score=top_sim))
               else:
                   decisions.append(DeltaDecision(action="create", parsed_row=row))
       else:
           for row in remaining_rows:
               decisions.append(DeltaDecision(action="create", parsed_row=row))

       # 3) disable templates não referenciados
       for t in existing_templates:
           if id(t) not in matched_template_ids:
               if t.active:
                   decisions.append(DeltaDecision(action="disable", existing_template=t))
               else:
                   decisions.append(DeltaDecision(action="noop", existing_template=t))

       return decisions
   ```

6. `polaris/expenses/domain/__init__.py` (vazio ou re-export).

**Convenções:**

- Zero `import sqlalchemy`, `import langchain`, `import pydantic` no domain
- `dataclass` puro, métodos puros
- Code em inglês

---

### Grupo 3 — Embeddings (um agente, paralelo com 2, após aprovação)

**Tarefa:** implementar `polaris/expenses/_embeddings.py`.

1. `polaris/expenses/_embeddings.py`:
   ```python
   import math
   from typing import Protocol


   _BUCKET_SIZE = 4096


   class Embedder(Protocol):
       def embed(self, texts: list[str]) -> list[list[float]]: ...


   class HashingEmbedder:
       """Deterministic feature-hashing embedder. Zero-cost; default in MVP."""

       def __init__(self, bucket_size: int = _BUCKET_SIZE) -> None:
           self.bucket_size = bucket_size

       def embed(self, texts: list[str]) -> list[list[float]]:
           return [self._embed_one(t) for t in texts]

       def _embed_one(self, text: str) -> list[float]:
           tokens = (text or "").lower().split()
           vec = [0.0] * self.bucket_size
           for tok in tokens:
               idx = hash(tok) % self.bucket_size
               vec[idx] += 1.0
           norm = math.sqrt(sum(v * v for v in vec))
           if norm == 0:
               return vec
           return [v / norm for v in vec]


   class LLMEmbedder:
       """Skeleton — activation pending env-driven configuration in a future feature."""

       def __init__(self, model: str = "text-embedding-3-small") -> None:
           self.model = model

       def embed(self, texts: list[str]) -> list[list[float]]:
           raise NotImplementedError("LLMEmbedder activation pending — use HashingEmbedder for MVP")


   def cosine_similarity(a: list[float], b: list[float]) -> float:
       if len(a) != len(b):
           raise ValueError(f"vector length mismatch: {len(a)} vs {len(b)}")
       dot = sum(x * y for x, y in zip(a, b))
       na = math.sqrt(sum(x * x for x in a))
       nb = math.sqrt(sum(y * y for y in b))
       if na == 0 or nb == 0:
           return 0.0
       return dot / (na * nb)
   ```

**Validação:** `pytest tests/unit/expenses/test_embeddings.py` passa.

**Nota crítica:** Python `hash(str)` tem aleatorização por process (`PYTHONHASHSEED`). Para evitar não-determinismo entre processos, usar `hashlib.md5(tok.encode()).digest()[:4]` interpretado como int. Substituir `hash(tok)` por:
```python
import hashlib
def _stable_hash(s: str) -> int:
    return int.from_bytes(hashlib.md5(s.encode()).digest()[:4], "big")
```
Documentar a decisão e usar consistentemente.

---

### Grupo 4 — Mapper + Repository (um agente, depende de Grupo 2)

**Tarefa:** implementar `polaris/expenses/mapper.py` e `polaris/expenses/repository.py`.

1. `polaris/expenses/mapper.py`:
   ```python
   from polaris.db.mapper import Mapper
   from polaris.db.models.fixed_expense_template import FixedExpenseTemplateModel
   from polaris.expenses.domain.fixed_expense_template import FixedExpenseTemplate


   class FixedExpenseTemplateMapper(Mapper[FixedExpenseTemplateModel, FixedExpenseTemplate]):
       model_cls = FixedExpenseTemplateModel
       entity_cls = FixedExpenseTemplate
       # The generic Mapper handles the field-by-field copy; if its API requires
       # explicit fields list or transforms (enum to string, UUID to string),
       # follow the cards/mapper.py example.
   ```
   Verificar `polaris/cards/mapper.py` para o shape exato esperado pelo `Mapper` genérico.

2. `polaris/expenses/repository.py`:
   ```python
   from sqlalchemy import func, select
   from sqlalchemy.orm import Session

   from polaris.db.models.fixed_expense_template import FixedExpenseTemplateModel
   from polaris.db.upsert import upsert_returning
   from polaris.expenses.domain.fixed_expense_template import FixedExpenseTemplate
   from polaris.expenses.mapper import FixedExpenseTemplateMapper


   class FixedExpenseTemplateRepository:
       def __init__(self, session: Session) -> None:
           self.session = session
           self.mapper = FixedExpenseTemplateMapper()

       def list_active(self) -> list[FixedExpenseTemplate]:
           rows = self.session.execute(
               select(FixedExpenseTemplateModel).where(FixedExpenseTemplateModel.active.is_(True))
           ).scalars().all()
           return [self.mapper.to_entity(r) for r in rows]

       def list_all(self) -> list[FixedExpenseTemplate]:
           rows = self.session.execute(select(FixedExpenseTemplateModel)).scalars().all()
           return [self.mapper.to_entity(r) for r in rows]

       def find_by_description(self, description: str) -> FixedExpenseTemplate | None:
           row = self.session.execute(
               select(FixedExpenseTemplateModel)
               .where(func.lower(FixedExpenseTemplateModel.description) == description.lower())
           ).scalar_one_or_none()
           return self.mapper.to_entity(row) if row else None

       def upsert(self, template: FixedExpenseTemplate) -> FixedExpenseTemplate:
           values = self.mapper.entity_to_columns(template)  # expects helper on Mapper
           # If `entity_to_columns` doesn't exist, build dict explicitly here.
           result = upsert_returning(
               self.session, FixedExpenseTemplateModel,
               conflict_target=[func.lower(FixedExpenseTemplateModel.description)],
               values=values,
           )
           return self.mapper.to_entity(result)

       def save(self, template: FixedExpenseTemplate) -> FixedExpenseTemplate:
           if template.id is None:
               return self.upsert(template)
           row = self.session.get(FixedExpenseTemplateModel, template.id)
           if row is None:
               return self.upsert(template)
           self.mapper.to_model(template, row=row)
           self.session.flush()
           return self.mapper.to_entity(row)
   ```
   Adaptar conforme API real do `Mapper` e `upsert_returning` — confirmar lendo `polaris/db/mapper.py` e `polaris/db/upsert.py`.

3. Validar:
   - `pytest tests/integration/expenses/test_repository.py -v` passa

---

### Grupo 5 — Service (um agente, depende de 2, 3, 4)

**Tarefa:** implementar `polaris/expenses/service.py` e `polaris/expenses/__init__.py`.

1. `polaris/expenses/service.py`:
   ```python
   from dataclasses import dataclass, field
   from datetime import datetime, timezone
   from decimal import Decimal
   from typing import Literal
   from uuid import UUID

   from loguru import logger
   from sqlalchemy.orm import Session

   from polaris.db.enums import ExpenseKind
   from polaris.expenses._embeddings import HashingEmbedder
   from polaris.expenses.domain.fixed_expense_template import FixedExpenseTemplate
   from polaris.expenses.domain.services.delta_sync_planner import (
       Embedder,
       ParsedFixedExpenseRow as PlannerRow,
       plan_delta,
   )
   from polaris.expenses.repository import FixedExpenseTemplateRepository
   from polaris.ingestion.parsers.spreadsheet import (
       ParsedFixedExpenseRow,
       SpreadsheetParseResult,
   )


   @dataclass
   class PendingQuestion:
       parsed_row: ParsedFixedExpenseRow
       candidates: list[FixedExpenseTemplate]
       kind: Literal["ambiguous_match"] = "ambiguous_match"


   @dataclass
   class DeltaSyncResult:
       created: list[FixedExpenseTemplate] = field(default_factory=list)
       updated: list[FixedExpenseTemplate] = field(default_factory=list)
       disabled: list[FixedExpenseTemplate] = field(default_factory=list)
       unchanged: list[FixedExpenseTemplate] = field(default_factory=list)
       pending_questions: list[PendingQuestion] = field(default_factory=list)


   class ExpensesService:
       def __init__(self, session: Session, embedder: Embedder | None = None) -> None:
           self.session = session
           self.repo = FixedExpenseTemplateRepository(session)
           self.embedder = embedder or HashingEmbedder()

       def apply_spreadsheet_delta(
           self, parse_result: SpreadsheetParseResult, *,
           ingestion_id: UUID | None = None, now: datetime | None = None,
       ) -> DeltaSyncResult:
           now = now or datetime.now(timezone.utc)
           existing = self.repo.list_all()
           planner_rows = [
               PlannerRow(description=r.description, due_day=r.due_day, value=r.value, raw_row=r.raw_row)
               for r in parse_result.rows
           ]
           decisions = plan_delta(
               parsed_rows=planner_rows, existing_templates=existing, embedder=self.embedder,
           )

           result = DeltaSyncResult()
           # Build a map planner_row → original parsed_row for pending_questions
           parsed_by_desc = {r.description.lower(): r for r in parse_result.rows}

           for d in decisions:
               if d.action == "create":
                   tpl = FixedExpenseTemplate(
                       id=None, description=d.parsed_row.description, category="other",
                       due_day=d.parsed_row.due_day, default_value=d.parsed_row.value,
                       kind=ExpenseKind.recurring, subscription_subcategory=None,
                       commitment_id=None, active=True,
                       created_at=None, disabled_at=None, ingestion_id=ingestion_id,
                   )
                   created = self.repo.upsert(tpl)
                   result.created.append(created)
                   logger.info("delta_sync: created template description={} value={}", created.description, created.default_value)

               elif d.action == "update_value":
                   t = d.existing_template
                   changed = t.update_default_value(d.parsed_row.value)
                   if changed:
                       saved = self.repo.save(t)
                       result.updated.append(saved)
                       logger.info("delta_sync: updated template description={} new_value={}", t.description, t.default_value)
                   else:
                       result.unchanged.append(t)

               elif d.action == "disable":
                   t = d.existing_template
                   t.disable(now)
                   saved = self.repo.save(t)
                   result.disabled.append(saved)
                   logger.info("delta_sync: disabled template description={}", t.description)

               elif d.action == "noop":
                   if d.existing_template:
                       result.unchanged.append(d.existing_template)

               elif d.action == "ambiguous":
                   parsed = parsed_by_desc.get(d.parsed_row.description.lower())
                   if parsed is None:
                       parsed = ParsedFixedExpenseRow(
                           description=d.parsed_row.description,
                           due_day=d.parsed_row.due_day,
                           value=d.parsed_row.value,
                           raw_row=d.parsed_row.raw_row,
                       )
                   result.pending_questions.append(PendingQuestion(
                       parsed_row=parsed, candidates=d.candidates,
                   ))
                   logger.warning(
                       "delta_sync: ambiguous match for {} ({} candidates, top sim={})",
                       d.parsed_row.description, len(d.candidates), d.similarity_score,
                   )

           return result
   ```

2. `polaris/expenses/__init__.py`:
   ```python
   from polaris.expenses.domain.exceptions import (
       InvalidTemplateError,
       TemplateAlreadyActiveError,
       TemplateAlreadyDisabledError,
   )
   from polaris.expenses.domain.fixed_expense_template import FixedExpenseTemplate
   from polaris.expenses.repository import FixedExpenseTemplateRepository
   from polaris.expenses.service import (
       DeltaSyncResult,
       ExpensesService,
       PendingQuestion,
   )

   __all__ = [
       "DeltaSyncResult",
       "ExpensesService",
       "FixedExpenseTemplate",
       "FixedExpenseTemplateRepository",
       "InvalidTemplateError",
       "PendingQuestion",
       "TemplateAlreadyActiveError",
       "TemplateAlreadyDisabledError",
   ]
   ```

3. Validar:
   - `pytest tests/unit/expenses tests/integration/expenses` passa
   - `pytest` (suíte completa) passa
   - `ruff check polaris tests` passa

**Convenções obrigatórias:**

- Service não chama `session.commit()` nem `session.rollback()`
- Service não importa `FixedExpenseTemplateModel` direto
- Domain pure (sem ORM/framework)

---

## Condição de Conclusão

- Todos os critérios de aceitação do `spec.md` satisfeitos.
- `pytest tests/unit/expenses tests/integration/expenses` passa.
- `pytest` (suíte completa) passa.
- `ruff check polaris tests` passa.
- Atualizar `.specs/state.md`: `22_delta_sync_spreadsheet` → `concluida`.
- Registrar em `.specs/notes.md`:
  - **Slice DDD `polaris/expenses/`** introduzida — segue exemplar `polaris/cards/`. Próximas slices ricas (futuras 27, 34) consomem a mesma estrutura.
  - **HashingEmbedder com `hashlib.md5`** (não `hash()` builtin) — determinismo entre processos. Documentar para consumidores que dependem de reprodutibilidade.
  - **Limiares default** (`fuzzy_threshold=0.85`, `ambiguous_threshold=0.70`, `margin=0.05`) — foram chutes informados. Ajustar se delta sync ficar ruidoso na prática.
  - **`update_value` em template inativo:** planner devolve `noop` (não reativa automaticamente). Caso de uso real raro; reativação fica para iteração futura.
  - Service não comita — entrypoint da feature 25 (handler do bot) abre a transação, recebe `DeltaSyncResult` (com pending_questions), formata, persiste depois da confirmação.
