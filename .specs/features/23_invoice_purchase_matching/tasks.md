# Tasks — Feature 23: invoice_purchase_matching

## Antes de Começar

Leia antes de escrever qualquer linha:

- `.specs/features/23_invoice_purchase_matching/spec.md`
- `CLAUDE.md`:
  - "Slice DDD exemplar: `polaris/cards/`" — esta feature **estende** a slice
  - "Camadas — controller / service / domain / repository"
  - "Anti-padrões"
- `.specs/prd.md` [§5.1.5 Fatura do cartão de crédito](../../prd.md#515-fatura-do-cartão-de-crédito) — fonte primária; pipeline de matching
- `.specs/schema.md` invariantes "Cartões e faturas"; "Padrão de persistência por chave única"
- `polaris/cards/` — **toda a slice atual**:
  - `polaris/cards/domain/invoice.py` (Aggregate `Invoice` + value object `InvoiceLine`)
  - `polaris/cards/domain/exceptions.py`
  - `polaris/cards/repository.py` (atual: `InvoiceRepository`)
  - `polaris/cards/service.py` (atual: `CardsService.close_due_invoices`)
  - `polaris/cards/mapper.py` (`InvoiceMapper` + `InvoiceLineMapper`)
- `polaris/expenses/_embeddings.py` (feature 22) — reusar `Embedder`, `HashingEmbedder`, `cosine_similarity`
- `polaris/db/upsert.py` — `upsert_returning`
- `polaris/ingestion/parsers/invoice.py` (feature 20) — `InvoiceParseResult`, `ParsedInvoiceLine`, `ParsedInvoiceHeader`
- `.specs/notes.md` — entrada "Slice DDD exemplar: `polaris/cards/`"

Não ler:

- Spec 25 (confirmação) — consumidora; trabalho dela
- Spec 26 (`ingestion_log`)
- Spec 50 (invoice_closing_job)
- Specs do bloco 1.3, 1.4

---

## Plano de Execução

TDD aplica. Slice DDD existente sendo estendida; muitos arquivos. Cinco grupos:

- **Grupo 1 — testes** (sequencial, **pausa para aprovação**): unit + integration tests.
- **Grupo 2 — domain `CreditCard` + `CreditCardPurchase`** (paralelo com 3): aggregates puros + exceções.
- **Grupo 3 — matcher domain service** (paralelo com 2): `invoice_matcher.py` puro.
- **Grupo 4 — Mappers + Repositories** (depende de 2): estende `mapper.py` e `repository.py` da slice cards. Toca DB.
- **Grupo 5 — Service** (depende de 2, 3, 4): estende `CardsService.apply_invoice_parse`.

---

### Grupo 1 — Testes (um agente)

**Tarefa:** escrever testes — sem implementar.

1. Estrutura:
   - `tests/unit/cards/__init__.py` (criar se não existe)
   - `tests/unit/cards/test_credit_card_domain.py`
   - `tests/unit/cards/test_credit_card_purchase_domain.py`
   - `tests/unit/cards/test_invoice_matcher.py`
   - `tests/integration/cards/test_credit_card_repository.py`
   - `tests/integration/cards/test_credit_card_purchase_repository.py`
   - `tests/integration/cards/test_apply_invoice_parse.py`

2. Cobertura conforme spec. Para o matcher, usar fake embedder:
   ```python
   class FakeEmbedder:
       def __init__(self, mapping: dict[str, list[float]]) -> None:
           self.mapping = mapping
       def embed(self, texts: list[str]) -> list[list[float]]:
           return [self.mapping.get(t, [0.0] * 4096) for t in texts]
   ```

3. Para `apply_invoice_parse`, usar fixture `integration_db_session` e injetar `embedder=FakeEmbedder(...)` no `CardsService` (Grupo 5 vai expor essa injeção).

4. **Parar após criar testes.** Aguardar aprovação.

---

### Grupo 2 — Domain `CreditCard` + `CreditCardPurchase` (um agente, paralelo com 3, após aprovação)

**Tarefa:** implementar entidades puras.

1. `polaris/db/enums.py` — adicionar (se ainda não existir):
   ```python
   class CardBrand(str, Enum):
       visa = "visa"
       mastercard = "mastercard"
       amex = "amex"
       elo = "elo"
       other = "other"
   ```

2. `polaris/cards/domain/exceptions.py` — adicionar:
   ```python
   class InvalidCreditCardError(Exception): pass
   class InvalidPurchaseError(Exception): pass
   class CardClosingDayAlreadySetError(Exception): pass
   ```

3. `polaris/cards/domain/credit_card.py`:
   ```python
   from dataclasses import dataclass
   from uuid import UUID

   from polaris.db.enums import CardBrand
   from polaris.cards.domain.exceptions import (
       CardClosingDayAlreadySetError,
       InvalidCreditCardError,
   )


   @dataclass
   class CreditCard:
       id: UUID | None
       nickname: str
       last_four_digits: str | None
       brand: CardBrand
       closing_day: int | None
       active: bool

       def __post_init__(self) -> None:
           if not self.nickname or not self.nickname.strip():
               raise InvalidCreditCardError("nickname is required")
           self.nickname = self.nickname.strip()
           if self.last_four_digits is not None:
               if not (self.last_four_digits.isdigit() and len(self.last_four_digits) == 4):
                   raise InvalidCreditCardError(f"last_four_digits must be 4 digits, got {self.last_four_digits!r}")
           if self.closing_day is not None and not 1 <= self.closing_day <= 31:
               raise InvalidCreditCardError(f"closing_day must be 1..31, got {self.closing_day}")

       def set_closing_day(self, day: int) -> bool:
           if not 1 <= day <= 31:
               raise InvalidCreditCardError(f"closing_day must be 1..31, got {day}")
           if self.closing_day is None:
               self.closing_day = day
               return True
           if self.closing_day == day:
               return False
           raise CardClosingDayAlreadySetError(
               f"closing_day already {self.closing_day}; refusing to overwrite with {day}"
           )
   ```

4. `polaris/cards/domain/credit_card_purchase.py`:
   ```python
   from dataclasses import dataclass
   from datetime import date
   from decimal import Decimal
   from uuid import UUID

   from polaris.db.enums import SubscriptionSubcategory
   from polaris.cards.domain.exceptions import InvalidPurchaseError


   @dataclass
   class CreditCardPurchase:
       id: UUID | None
       card_id: UUID
       description: str
       purchase_date: date
       total_value: Decimal
       monthly_value: Decimal
       installments_total: int
       first_installment_month: str
       last_installment_month: str
       subscription_subcategory: SubscriptionSubcategory | None

       def __post_init__(self) -> None:
           if not self.description or not self.description.strip():
               raise InvalidPurchaseError("description is required")
           self.description = self.description.strip()
           if self.installments_total < 1:
               raise InvalidPurchaseError(f"installments_total must be >= 1, got {self.installments_total}")
           if self.monthly_value <= 0:
               raise InvalidPurchaseError(f"monthly_value must be positive, got {self.monthly_value}")
           if self.total_value <= 0:
               raise InvalidPurchaseError(f"total_value must be positive, got {self.total_value}")
           if self.first_installment_month > self.last_installment_month:
               raise InvalidPurchaseError(
                   f"first_installment_month {self.first_installment_month} > last_installment_month {self.last_installment_month}"
               )

       def update_last_installment_month(self, new: str) -> bool:
           if new == self.last_installment_month:
               return False
           if new < self.first_installment_month:
               raise InvalidPurchaseError(
                   f"last_installment_month {new} cannot be before first {self.first_installment_month}"
               )
           self.last_installment_month = new
           return True
   ```

**Validação:** `pytest tests/unit/cards/test_credit_card_domain.py tests/unit/cards/test_credit_card_purchase_domain.py` passa.

---

### Grupo 3 — Matcher (um agente, paralelo com 2, após aprovação)

**Tarefa:** implementar `polaris/cards/domain/services/invoice_matcher.py`.

1. `polaris/cards/domain/services/__init__.py` (vazio se não existe).

2. `polaris/cards/domain/services/invoice_matcher.py`:
   ```python
   from dataclasses import dataclass, field
   from typing import Literal, Protocol
   from uuid import UUID

   from polaris.cards.domain.credit_card_purchase import CreditCardPurchase


   class Embedder(Protocol):
       def embed(self, texts: list[str]) -> list[list[float]]: ...


   @dataclass
   class _MatcherParsedLine:
       """Narrow shape of ParsedInvoiceLine used by the matcher.
       Avoids domain importing from ingestion."""
       description: str
       value: "Decimal"
       installment_current: int
       installments_total: int
       last_installment_month: str
       raw_description: str


   @dataclass
   class MatchDecision:
       action: Literal["create_purchase", "match_purchase", "ambiguous"]
       parsed_line: _MatcherParsedLine
       first_installment_month: str
       existing_purchase: CreditCardPurchase | None = None
       candidates: list[CreditCardPurchase] = field(default_factory=list)
       similarity_score: float | None = None


   def _shift_year_month(ym: str, months_offset: int) -> str:
       y, m = map(int, ym.split("-"))
       total = (y * 12 + (m - 1)) - months_offset
       ny, nm = total // 12, total % 12 + 1
       return f"{ny:04d}-{nm:02d}"


   def match_invoice_lines(
       *, parsed_lines: list[_MatcherParsedLine], reference_month: str, card_id: UUID,
       existing_purchases: list[CreditCardPurchase],
       embedder: Embedder,
       fuzzy_threshold: float = 0.85, ambiguous_threshold: float = 0.70, margin: float = 0.05,
   ) -> list[MatchDecision]:
       from polaris.expenses._embeddings import cosine_similarity

       decisions: list[MatchDecision] = []
       for parsed in parsed_lines:
           first_im = _shift_year_month(reference_month, parsed.installment_current - 1)
           # exact
           exact = next(
               (p for p in existing_purchases
                if p.card_id == card_id
                and p.description.lower() == parsed.description.lower()
                and p.installments_total == parsed.installments_total
                and p.first_installment_month == first_im),
               None,
           )
           if exact is not None:
               decisions.append(MatchDecision(
                   action="match_purchase", parsed_line=parsed,
                   first_installment_month=first_im, existing_purchase=exact,
               ))
               continue
           # fuzzy — restringe ao mesmo card+installments_total+first_installment_month
           candidates_pool = [
               p for p in existing_purchases
               if p.card_id == card_id
               and p.installments_total == parsed.installments_total
               and p.first_installment_month == first_im
           ]
           if not candidates_pool:
               decisions.append(MatchDecision(
                   action="create_purchase", parsed_line=parsed,
                   first_installment_month=first_im,
               ))
               continue
           texts = [parsed.description] + [p.description for p in candidates_pool]
           vecs = embedder.embed(texts)
           parsed_vec = vecs[0]
           sims = sorted(
               ((cosine_similarity(parsed_vec, v), p) for v, p in zip(vecs[1:], candidates_pool)),
               key=lambda pair: pair[0], reverse=True,
           )
           top_sim, top_p = sims[0]
           second_sim = sims[1][0] if len(sims) > 1 else 0.0
           if top_sim >= fuzzy_threshold and (top_sim - second_sim) >= margin:
               decisions.append(MatchDecision(
                   action="match_purchase", parsed_line=parsed,
                   first_installment_month=first_im, existing_purchase=top_p,
                   similarity_score=top_sim,
               ))
           elif top_sim >= ambiguous_threshold:
               cands = [p for s, p in sims if s >= ambiguous_threshold]
               decisions.append(MatchDecision(
                   action="ambiguous", parsed_line=parsed,
                   first_installment_month=first_im, candidates=cands,
                   similarity_score=top_sim,
               ))
           else:
               decisions.append(MatchDecision(
                   action="create_purchase", parsed_line=parsed,
                   first_installment_month=first_im,
               ))
       return decisions
   ```

**Validação:** `pytest tests/unit/cards/test_invoice_matcher.py` passa.

---

### Grupo 4 — Mappers + Repositories (um agente, depende de 2)

**Tarefa:** estender `polaris/cards/mapper.py` e `polaris/cards/repository.py`.

1. Estender `polaris/cards/mapper.py`:
   ```python
   from polaris.db.models.credit_card import CreditCardModel
   from polaris.db.models.credit_card_purchase import CreditCardPurchaseModel
   from polaris.cards.domain.credit_card import CreditCard
   from polaris.cards.domain.credit_card_purchase import CreditCardPurchase


   class CreditCardMapper(Mapper[CreditCardModel, CreditCard]):
       model_cls = CreditCardModel
       entity_cls = CreditCard


   class CreditCardPurchaseMapper(Mapper[CreditCardPurchaseModel, CreditCardPurchase]):
       model_cls = CreditCardPurchaseModel
       entity_cls = CreditCardPurchase
   ```
   Adaptar a estrutura conforme `polaris/db/mapper.py` realmente expõe (verificar `Mapper` genérico).

2. Estender `polaris/cards/repository.py` com `CreditCardRepository` e `CreditCardPurchaseRepository`:
   ```python
   from sqlalchemy import func, select

   from polaris.db.upsert import upsert_returning
   from polaris.db.models.credit_card import CreditCardModel
   from polaris.db.models.credit_card_purchase import CreditCardPurchaseModel
   from polaris.cards.mapper import (
       CreditCardMapper,
       CreditCardPurchaseMapper,
   )


   class CreditCardRepository:
       def __init__(self, session: Session) -> None:
           self.session = session
           self.mapper = CreditCardMapper()

       def find_by_last_four(self, four: str) -> list[CreditCard]:
           rows = self.session.execute(
               select(CreditCardModel).where(CreditCardModel.last_four_digits == four)
           ).scalars().all()
           return [self.mapper.to_entity(r) for r in rows]

       def find_by_id(self, id_: UUID) -> CreditCard | None:
           row = self.session.get(CreditCardModel, id_)
           return self.mapper.to_entity(row) if row else None

       def save(self, card: CreditCard) -> CreditCard:
           if card.id is None:
               return self.upsert(card)
           row = self.session.get(CreditCardModel, card.id)
           if row is None:
               return self.upsert(card)
           self.mapper.to_model(card, row=row)
           self.session.flush()
           return self.mapper.to_entity(row)

       def upsert(self, card: CreditCard) -> CreditCard:
           values = self.mapper.entity_to_columns(card)
           result = upsert_returning(
               self.session, CreditCardModel,
               conflict_target=[CreditCardModel.nickname], values=values,
           )
           return self.mapper.to_entity(result)


   class CreditCardPurchaseRepository:
       def __init__(self, session: Session) -> None:
           self.session = session
           self.mapper = CreditCardPurchaseMapper()

       def list_by_card_and_installments(self, card_id, installments_total) -> list[CreditCardPurchase]:
           rows = self.session.execute(
               select(CreditCardPurchaseModel).where(
                   CreditCardPurchaseModel.card_id == card_id,
                   CreditCardPurchaseModel.installments_total == installments_total,
               )
           ).scalars().all()
           return [self.mapper.to_entity(r) for r in rows]

       def list_by_card(self, card_id) -> list[CreditCardPurchase]:
           rows = self.session.execute(
               select(CreditCardPurchaseModel).where(CreditCardPurchaseModel.card_id == card_id)
           ).scalars().all()
           return [self.mapper.to_entity(r) for r in rows]

       def find_exact(self, card_id, description: str, installments_total: int, first_installment_month: str) -> CreditCardPurchase | None:
           row = self.session.execute(
               select(CreditCardPurchaseModel).where(
                   CreditCardPurchaseModel.card_id == card_id,
                   func.lower(CreditCardPurchaseModel.description) == description.lower(),
                   CreditCardPurchaseModel.installments_total == installments_total,
                   CreditCardPurchaseModel.first_installment_month == first_installment_month,
               )
           ).scalar_one_or_none()
           return self.mapper.to_entity(row) if row else None

       def upsert(self, purchase: CreditCardPurchase) -> CreditCardPurchase:
           values = self.mapper.entity_to_columns(purchase)
           result = upsert_returning(
               self.session, CreditCardPurchaseModel,
               conflict_target=[
                   CreditCardPurchaseModel.card_id,
                   func.lower(CreditCardPurchaseModel.description),
                   CreditCardPurchaseModel.installments_total,
                   CreditCardPurchaseModel.first_installment_month,
               ],
               values=values,
           )
           return self.mapper.to_entity(result)

       def save(self, purchase: CreditCardPurchase) -> CreditCardPurchase:
           if purchase.id is None:
               return self.upsert(purchase)
           row = self.session.get(CreditCardPurchaseModel, purchase.id)
           if row is None:
               return self.upsert(purchase)
           self.mapper.to_model(purchase, row=row)
           self.session.flush()
           return self.mapper.to_entity(row)
   ```

3. Estender `InvoiceRepository` (já existente) com:
   - `def upsert_invoice(self, invoice: Invoice) -> Invoice` por `(card_id, reference_month)` se ainda não tem
   - `def upsert_line(self, line: InvoiceLine) -> InvoiceLine` por `(invoice_id, purchase_id, installment_number)`

   Confirmar lendo `polaris/cards/repository.py` o que falta.

4. Validar:
   - `pytest tests/integration/cards/test_credit_card_repository.py tests/integration/cards/test_credit_card_purchase_repository.py` passa

---

### Grupo 5 — Service (um agente, depende de 2, 3, 4)

**Tarefa:** estender `CardsService.apply_invoice_parse`.

1. `polaris/cards/service.py` — adicionar:
   ```python
   from dataclasses import dataclass, field
   from datetime import date, datetime, timezone
   from decimal import Decimal
   from typing import Literal
   from uuid import UUID

   from loguru import logger

   from polaris.cards.domain.credit_card import CreditCard
   from polaris.cards.domain.credit_card_purchase import CreditCardPurchase
   from polaris.cards.domain.invoice import Invoice, InvoiceLine
   from polaris.cards.domain.services.invoice_matcher import (
       Embedder,
       _MatcherParsedLine,
       match_invoice_lines,
   )
   from polaris.cards.repository import (
       CreditCardPurchaseRepository,
       CreditCardRepository,
       InvoiceRepository,
   )
   from polaris.expenses._embeddings import HashingEmbedder
   from polaris.ingestion.parsers.invoice import (
       InvoiceParseResult,
       ParsedInvoiceHeader,
       ParsedInvoiceLine,
   )


   @dataclass
   class InvoicePendingQuestion:
       kind: Literal["card_not_found", "card_ambiguous", "ambiguous_match"]
       parsed_line: ParsedInvoiceLine | None = None
       candidates: list = field(default_factory=list)
       parse_header: ParsedInvoiceHeader | None = None


   @dataclass
   class InvoiceApplyResult:
       invoice: Invoice | None = None
       created_purchases: list[CreditCardPurchase] = field(default_factory=list)
       matched_purchases: list[CreditCardPurchase] = field(default_factory=list)
       created_lines: list[InvoiceLine] = field(default_factory=list)
       pending_questions: list[InvoicePendingQuestion] = field(default_factory=list)
       card_closing_day_set: bool = False


   class CardsService:
       # ... código existente

       def __init__(self, session: Session, embedder: Embedder | None = None) -> None:
           # extend existing __init__ or add this if it's the first time taking embedder
           self.session = session
           self.invoice_repo = InvoiceRepository(session)
           self.card_repo = CreditCardRepository(session)
           self.purchase_repo = CreditCardPurchaseRepository(session)
           self.embedder = embedder or HashingEmbedder()

       def apply_invoice_parse(
           self, parse: InvoiceParseResult, *,
           ingestion_id: UUID, now: datetime | None = None,
       ) -> InvoiceApplyResult:
           result = InvoiceApplyResult()
           now = now or datetime.now(timezone.utc)
           header = parse.header

           # 1. Resolve card
           if header.last_four_digits is None:
               result.pending_questions.append(InvoicePendingQuestion(
                   kind="card_not_found", parse_header=header,
               ))
               logger.warning("apply_invoice: card_not_found (no last_four_digits)")
               return result

           cards = self.card_repo.find_by_last_four(header.last_four_digits)
           if len(cards) == 0:
               result.pending_questions.append(InvoicePendingQuestion(
                   kind="card_not_found", parse_header=header,
               ))
               logger.warning("apply_invoice: card_not_found last_four={}", header.last_four_digits)
               return result
           if len(cards) > 1:
               result.pending_questions.append(InvoicePendingQuestion(
                   kind="card_ambiguous", candidates=cards, parse_header=header,
               ))
               logger.warning("apply_invoice: card_ambiguous last_four={} ({} cards)", header.last_four_digits, len(cards))
               return result

           card = cards[0]

           # 2. Closing day backfill
           if header.closing_date is not None:
               try:
                   changed = card.set_closing_day(header.closing_date.day)
                   if changed:
                       self.card_repo.save(card)
                       result.card_closing_day_set = True
                       logger.info("apply_invoice: populated card.closing_day={} for card {}", header.closing_date.day, card.nickname)
               except Exception as exc:
                   logger.warning("apply_invoice: closing_day backfill skipped: {}", exc)

           if header.reference_month is None:
               # cannot proceed without reference_month — feature 25 will need to ask
               result.pending_questions.append(InvoicePendingQuestion(
                   kind="card_not_found", parse_header=header,  # use a more specific kind in future
               ))
               return result

           # 3. Persist invoice header (upsert by (card_id, reference_month))
           invoice = self.invoice_repo.upsert_invoice(Invoice(
               id=None, card_id=card.id, reference_month=header.reference_month,
               closing_date=header.closing_date, due_date=header.due_date,
               total_value=header.total_value or Decimal("0"),
               status="draft",  # preserved if already closed by upsert semantics
               ingestion_id=ingestion_id, ingested_at=now,
               lines=[],  # lines added below
           ))
           # If invoice already existed and was closed, preserve status
           # (upsert_returning policy: if conflict, only update mutable fields; status untouched)
           result.invoice = invoice

           # 4. Match lines
           narrow_lines = [
               _MatcherParsedLine(
                   description=l.description, value=l.value,
                   installment_current=l.installment_current,
                   installments_total=l.installments_total,
                   last_installment_month=l.last_installment_month,
                   raw_description=l.raw_description,
               ) for l in parse.lines
           ]
           existing = self.purchase_repo.list_by_card(card.id)
           decisions = match_invoice_lines(
               parsed_lines=narrow_lines, reference_month=header.reference_month,
               card_id=card.id, existing_purchases=existing, embedder=self.embedder,
           )

           for d, parsed_line in zip(decisions, parse.lines):
               if d.action == "ambiguous":
                   result.pending_questions.append(InvoicePendingQuestion(
                       kind="ambiguous_match", parsed_line=parsed_line, candidates=d.candidates,
                   ))
                   continue
               if d.action == "create_purchase":
                   purchase = CreditCardPurchase(
                       id=None, card_id=card.id, description=parsed_line.description,
                       purchase_date=date.fromisoformat(d.first_installment_month + "-01"),
                       total_value=parsed_line.value * parsed_line.installments_total,
                       monthly_value=parsed_line.value,
                       installments_total=parsed_line.installments_total,
                       first_installment_month=d.first_installment_month,
                       last_installment_month=parsed_line.last_installment_month,
                       subscription_subcategory=None,
                   )
                   purchase = self.purchase_repo.upsert(purchase)
                   result.created_purchases.append(purchase)
               else:  # match_purchase
                   purchase = d.existing_purchase
                   if purchase.update_last_installment_month(parsed_line.last_installment_month):
                       purchase = self.purchase_repo.save(purchase)
                   result.matched_purchases.append(purchase)

               line = self.invoice_repo.upsert_line(InvoiceLine(
                   id=None, invoice_id=invoice.id, purchase_id=purchase.id,
                   installment_number=parsed_line.installment_current,
                   value=parsed_line.value, raw_description=parsed_line.raw_description,
               ))
               result.created_lines.append(line)

           logger.info(
               "apply_invoice: card={} ref={} created_purchases={} matched={} lines={} pending={}",
               card.nickname, header.reference_month,
               len(result.created_purchases), len(result.matched_purchases),
               len(result.created_lines), len(result.pending_questions),
           )
           return result
   ```

2. `polaris/cards/__init__.py` — re-exportar `CreditCard`, `CreditCardPurchase`, `CreditCardRepository`, `CreditCardPurchaseRepository`, `InvoiceApplyResult`, `InvoicePendingQuestion`.

3. Validar:
   - `pytest tests/integration/cards/test_apply_invoice_parse.py -v` passa
   - `pytest` (suíte completa) passa
   - `ruff check polaris tests` passa

**Convenções obrigatórias:**

- Service não comita
- Service não importa `Model`
- Domain puro
- Upsert para todas as 3 chaves únicas

---

## Condição de Conclusão

- Todos os critérios de aceitação do `spec.md` satisfeitos.
- `pytest tests/unit/cards tests/integration/cards` passa.
- `pytest` (suíte completa) passa.
- `ruff check polaris tests` passa.
- Atualizar `.specs/state.md`: `23_invoice_purchase_matching` → `concluida`.
- Registrar em `.specs/notes.md`:
  - **Slice `polaris/cards/` agora cobre invoices, purchases e cards** — toda a entidade-cartão. Próximas features (35, 50) consomem.
  - **`first_installment_month` calculado** = `reference_month - (installment_current - 1)`; assumimos meses contíguos (sem skip). Em estornos/devoluções com salto de fatura, o cálculo desvia — feature 24 ou ajuste manual em `tools_cards` resolve.
  - **`total_value` da purchase = `monthly_value * installments_total`** — estimativa criada na 1ª linha vista; revisão fica fora do MVP. Documentado para que features de previsão (`forecasts`) saibam que valor pode ser nominal.
  - **Closing day backfill silencioso** se conflito (PRD §5.1.5 implica preencher; não diz o que fazer se mudar). Decisão: log warning, manter o existente. Reaver se o usuário relatar problema.
  - **`status=closed` é preservado** em re-upload — a feature `50_invoice_closing_job` é a única que transiciona draft → closed.
