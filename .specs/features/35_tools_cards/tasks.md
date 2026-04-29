# Tasks — Feature 35: tools_cards

## Antes de Começar

Leia antes de escrever qualquer linha:

- `.specs/features/35_tools_cards/spec.md`
- `CLAUDE.md`:
  - "Em `polaris/tools/`: 1 arquivo por grupo de tool"
  - "Pydantic v2"; "DDD: Domain rico em `cards/`"
  - "Service não comita; entrypoint owns UoW"
- `.specs/prd.md` [§5.1.5](../../prd.md#515-fatura-do-cartão-de-crédito), [§9.6](../../prd.md#96-marcar-pagamento-via-chat--comando-conversacional-sem-arquivo)
- `.specs/tools.md` [§6.2](../../tools.md#62-grupo-cards), [§5](../../tools.md#5-confirmação-para-tools-write-destrutivas)
- `.specs/schema.md` — `credit_card`, `credit_card_invoice`, `credit_card_purchase`, `credit_card_invoice_line`; UNIQUE constraints
- `.specs/notes.md` — feature 23 (slice `cards/` exemplar; padrões), feature 28 (categoria mora em purchase, não em line)
- `.specs/features/33_tool_loader_dispatcher/spec.md` — `Result`, registry, schema de tools
- `.specs/features/34_tools_expenses/spec.md` — padrão para a feature 35 (idêntico, escopo diferente)
- `polaris/cards/` — slice atual (service.py, repository.py, mapper.py, domain/)
- `polaris/tools/cards.py` (stub)
- `polaris/tools/_schemas/expenses.py` (feature 34 — referência de estilo)

Não ler:

- Specs de features 36-39 (irmãs)

---

## Plano de Execução

TDD aplica — extensões de service, regra de unicidade, lógica de remaining installments, protocolo de confirmação para `disable_card`.

- **Grupo 1 — testes** (sequencial, **pausa para aprovação**): unit + integration.
- **Grupo 2 — schemas + domain extensions** (paralelo com 3): `_schemas/cards.py`, `domain/credit_card.py::disable`, `domain/credit_card_purchase.py::installments_*`, exceções.
- **Grupo 3 — service + repository extensions** (paralelo com 2; final espera ambos): novos métodos em `CardsService` e repos.
- **Grupo 4 — tools wiring** (sequencial após 2+3): popular `polaris/tools/cards.py`.

---

### Grupo 1 — Testes (um agente)

**Tarefa:** escrever testes — sem implementar.

1. Estrutura:
   - `tests/unit/tools/test_cards_schemas.py`
   - `tests/unit/cards/test_domain_extensions.py` — `disable`, `installments_*`
   - `tests/unit/cards/test_service_extensions.py` — `add_card`, `list_cards`, `disable_card`, `resolve_card`
   - `tests/integration/cards/test_service_extensions.py`
   - `tests/integration/tools/test_tools_cards.py`

2. Cobertura: spec.md "Tests (unit)" e "Tests (integration)". Notas:
   - **`installments_remaining` boundary cases:** `last_installment_month == current_month` retorna 1; `last_installment_month < current_month` retorna 0; `last_installment_month > current_month` retorna delta + 1
   - **Confirmação:** `disable_card` `confirm=False` retorna `permission_denied`; `confirm=True` ok
   - **Conflito de unicidade:** popular cartão `nickname="Nubank"`, tentar `add_card(nickname="Nubank")` → `invalid_args`; idem `last_four_digits`
   - **`disable_card` não cascata:** popular cartão + invoice + purchase + lines; `disable_card` → `list_invoices(card_id=...)` ainda retorna a invoice; `list_purchases_active(...)` ainda retorna se em curso

3. **Parar após criar testes.** Aguardar aprovação.

---

### Grupo 2 — Schemas + Domain (um agente, paralelo com 3, após aprovação)

**Tarefa:** entregar schemas Pydantic e métodos de domínio.

1. Criar `polaris/tools/_schemas/cards.py` com os 7 schemas listados em spec.md "Arquivos Envolvidos / Criar". Reaproveitar validador `_validate_reference_month` da feature 34 (mover para `_schemas/_common.py` se ainda não foi extraído; senão, duplicar pequena helper local).

2. Modificar `polaris/cards/domain/credit_card.py`:
   ```python
   def disable(self, *, now: datetime) -> None:
       if not self.active:
           raise CardAlreadyDisabledError(self.id)
       self.active = False
       # No `disabled_at` column on credit_card per schema.md; only `active` flag.

   def is_active(self) -> bool:
       return self.active
   ```

3. Modificar `polaris/cards/domain/credit_card_purchase.py`:
   ```python
   from datetime import date

   def installments_paid(self, *, current_month: str) -> int:
       remaining = self.installments_remaining(current_month=current_month)
       return self.installments_total - remaining

   def installments_remaining(self, *, current_month: str) -> int:
       # current_month and last_installment_month are both YYYY-MM
       if self.last_installment_month < current_month:
           return 0
       cy, cm = (int(x) for x in current_month.split("-"))
       ly, lm = (int(x) for x in self.last_installment_month.split("-"))
       return (ly - cy) * 12 + (lm - cm) + 1
   ```

4. Estender `polaris/cards/domain/exceptions.py`:
   ```python
   class CardNotFoundError(CardsDomainError):
       pass


   class AmbiguousCardError(CardsDomainError):
       def __init__(self, candidates: list) -> None:
           self.candidates = candidates


   class CardAlreadyDisabledError(CardsDomainError):
       pass


   class PurchaseNotFoundError(CardsDomainError):
       pass


   class InvoiceNotFoundError(CardsDomainError):
       pass
   ```

5. Validar `pytest tests/unit/cards/test_domain_extensions.py tests/unit/tools/test_cards_schemas.py -v` passa.

---

### Grupo 3 — Service + Repository (um agente, paralelo com 2, após aprovação)

**Tarefa:** estender `CardsService` e repositories.

1. Modificar `polaris/cards/repository.py`:
   - **`CreditCardRepository`** — adicionar:
     - `list_all(*, include_inactive=False) -> list[CreditCard]` (default só active=true)
     - `find_by_nickname(nickname) -> CreditCard | None`
     - `find_by_last_four(last_four)` (já existe — confirmar; se retorna list, manter)
     - `disable(card_id, *, now) -> CreditCard`
   - **`InvoiceRepository`** — adicionar:
     - `list_by_filter(*, card_id=None, reference_month=None, status=None) -> list[Invoice]`
     - `find_by_card_and_month(card_id, reference_month) -> Invoice | None`
   - **`CreditCardPurchaseRepository`** — adicionar:
     - `list_active(*, card_id=None, current_month: str) -> list[CreditCardPurchase]` — filtra `last_installment_month >= current_month`
     - `find_by_description(card_id, description) -> list[CreditCardPurchase]` (case-insensitive via `func.lower`); pode retornar 0/1/N — caller decide ambiguidade
     - `get_lines(purchase_id) -> list[InvoiceLine]` (ordenado por reference_month)

2. Modificar `polaris/cards/service.py`:
   - Adicionar métodos como spec.md indicou. Pontos críticos:
     ```python
     def add_card(
         self, *, nickname, last_four_digits, brand, closing_day=None, now
     ) -> CreditCard:
         if self._cards.find_by_nickname(nickname) is not None:
             raise InvalidCreditCardError(f"nickname already exists: {nickname!r}")
         if last_four_digits is not None:
             existing = self._cards.find_by_last_four(last_four_digits)
             if existing:  # list or single — treat both
                 raise InvalidCreditCardError(
                     f"last_four_digits already exists: {last_four_digits!r}"
                 )
         card = CreditCard(
             id=str(uuid4()),
             nickname=nickname,
             last_four_digits=last_four_digits,
             brand=brand,
             closing_day=closing_day,
             active=True,
         )
         return self._cards.save(card)

     def resolve_card(
         self, *, card_id=None, nickname=None, last_four_digits=None
     ) -> CreditCard:
         if card_id is not None:
             card = self._cards.find_by_id(card_id)
             if card is None:
                 raise CardNotFoundError(card_id)
             return card
         if nickname is not None:
             card = self._cards.find_by_nickname(nickname)
             if card is None:
                 raise CardNotFoundError(nickname)
             return card
         if last_four_digits is not None:
             matches = self._cards.find_by_last_four(last_four_digits)
             if isinstance(matches, list):
                 if len(matches) == 0:
                     raise CardNotFoundError(last_four_digits)
                 if len(matches) > 1:
                     raise AmbiguousCardError(matches)
                 return matches[0]
             if matches is None:
                 raise CardNotFoundError(last_four_digits)
             return matches
         raise ValueError("must provide card_id, nickname, or last_four_digits")
     ```
   - Outros métodos (`disable_card`, `list_invoices`, `list_active_purchases`, `get_purchase_history`, `get_invoice_total`) seguindo a mesma forma — delegam aos repos com lógica fina de erro.

3. Validar `pytest tests/integration/cards/test_service_extensions.py tests/unit/cards/test_service_extensions.py -v` passa.

---

### Grupo 4 — Tools wiring (um agente, sequencial após 2+3)

**Tarefa:** popular `polaris/tools/cards.py` com 7 tools.

1. Modificar `polaris/tools/cards.py`. Estrutura idêntica à feature 34 — handlers privados `_list_cards`, `_add_card`, etc., cada um com `with get_session()` + try/commit/rollback + tradução de exceções de domínio para `Result.from_fail`. Lista helpers:
   ```python
   def _card_to_dict(card) -> dict:
       return {
           "id": card.id,
           "nickname": card.nickname,
           "last_four_digits": card.last_four_digits,
           "brand": card.brand if isinstance(card.brand, str) else card.brand.value,
           "closing_day": card.closing_day,
           "active": card.active,
       }


   def _invoice_to_dict(invoice, card_nickname=None) -> dict:
       return {
           "id": invoice.id,
           "card_id": invoice.card_id,
           "card_nickname": card_nickname,
           "reference_month": invoice.reference_month,
           "closing_date": invoice.closing_date.isoformat(),
           "due_date": invoice.due_date.isoformat(),
           "total_value": str(invoice.total_value),
           "status": invoice.status if isinstance(invoice.status, str) else invoice.status.value,
       }


   def _purchase_active_to_dict(purchase, current_month: str, card_nickname=None) -> dict:
       remaining = purchase.installments_remaining(current_month=current_month)
       paid = purchase.installments_paid(current_month=current_month)
       return {
           "purchase_id": purchase.id,
           "card_id": purchase.card_id,
           "card_nickname": card_nickname,
           "description": purchase.description,
           "monthly_value": str(purchase.monthly_value),
           "total_value": str(purchase.total_value),
           "installments_total": purchase.installments_total,
           "installments_paid": paid,
           "installments_remaining": remaining,
           "last_installment_month": purchase.last_installment_month,
           "subscription_subcategory": (
               purchase.subscription_subcategory.value
               if purchase.subscription_subcategory else None
           ),
       }
   ```

2. Implementação `disable_card` segue padrão de `disable_expense_template` — `confirm=False` retorna `permission_denied` com `retry_hint`; `confirm=True` desativa.

3. Em `get_invoice_total` sem identificador de cartão: chama `list_cards(active_only=True)` no repo; se 1 → resolve; se >1 → `Result.from_fail(invalid_args, "specify card_id or nickname (multiple active cards)", retry_hint=<list of nicknames>)`.

4. `register_group(...)` no fim (manter — auto-register).

5. Validar:
   - `pytest tests/integration/tools/test_tools_cards.py -v` passa
   - `pytest` (suíte completa) passa
   - `ruff check polaris tests` passa

**Convenções obrigatórias:**

- Code em inglês
- `loguru` em logs; sem `print`
- Tools owns_session
- `CardsService` não comita
- Pydantic v2
- Sem migration de schema

---

## Condição de Conclusão

- Todos os critérios de aceitação do `spec.md` satisfeitos
- `pytest tests/unit/cards tests/unit/tools/test_cards_schemas.py tests/integration/cards tests/integration/tools/test_tools_cards.py` passa
- `pytest` (suíte completa) passa
- `ruff check polaris tests` passa
- Atualizar `.specs/state.md`: `35_tools_cards` → `concluida`
- Registrar em `.specs/notes.md`:
  - **Feature 35 — `polaris/tools/cards.py` populado** com 7 tools (list/add/disable, list_invoices, list_purchases_active, get_purchase_history, get_invoice_total). Padrão idêntico ao da feature 34 — schemas em `_schemas/cards.py`, owns_session, exceções de domínio mapeadas para `Result.from_fail`.
  - **`CardsService.add_card` valida unicidade** em `nickname` E `last_four_digits` (parcial — só quando não null). UNIQUE constraints schema.md são fonte de verdade; service checa antes pra mensagem amigável (caso o IntegrityError vaza, é fallback).
  - **`disable_card` é destrutiva e não cascata** — `active=false` é flag soft; invoices/purchases/lines associadas seguem acessíveis. Decisão alinhada com schema.md "verdade histórica".
  - **`installments_remaining(current_month)` na entidade `CreditCardPurchase`** — calcula `(last_y - cur_y)*12 + (last_m - cur_m) + 1`; retorna 0 quando `last < current`. Reusada por feature 36 (`forecast_card_freed`) e tools de listagem.
  - **`get_invoice_total` resolve sozinho quando há único cartão ativo** — UX: usuário não precisa lembrar nome quando tem só 1 cartão. Múltiplos → exige `card_id` ou `nickname`.
  - **`get_purchase_history` aceita resolução por descrição + cartão** — múltiplos matches caem em ambiguidade explícita. Padrão reutilizado da feature 34 (`mark_expense_paid`).
