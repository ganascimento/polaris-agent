# Feature 35 — tools_cards

## Objetivo

Entregar o **grupo `cards`** de tools — gerenciamento de cartões de crédito, listagem de faturas e visibilidade de compras parceladas. Cobre o caso de uso "cadastrar cartão direto via chat" (PRD use case 2.7), consultas comuns sobre fatura do mês ("quanto fechou minha fatura do Nubank em abril?") e visibilidade de compras com parcelas em curso ("o que ainda falta pagar do notebook?"). Sem ele, o orquestrador roteia mensagens com intenção `route_to_cards` e cai num grupo vazio.

A feature entrega ~7 tools registradas em `polaris/tools/cards.py::get_tools()`, expostas no Turno 2 quando o orquestrador (feature 33) escolhe `route_to_cards`. Mesmo padrão da feature 34 — schemas Pydantic v2 em `polaris/tools/_schemas/cards.py`, handlers em `polaris/tools/cards.py`, owns_session pattern.

Tools entregues (alinhadas com tools.md §6.2):

| Tool                     | Tipo  | Função                                                                                                                                       |
| ------------------------ | ----- | -------------------------------------------------------------------------------------------------------------------------------------------- |
| `list_cards`             | read  | Lista cartões cadastrados (`active=true` por default; `include_inactive=True` mostra todos). Retorna `id, nickname, last_four_digits, brand, closing_day, active` |
| `add_card`               | write | Cadastra cartão (PRD §9.6 cita "cadastrar cartão direto via chat"). Args: `nickname`, `last_four_digits`, `brand`, `closing_day` (opcional) |
| `disable_card`           | write **destrutiva** | Marca `active=false` no cartão. Confirmação obrigatória. Não toca em invoices/purchases relacionadas (verdade histórica)   |
| `list_invoices`          | read  | Lista `credit_card_invoice` filtrado por `card_id` (opcional, default todos), `reference_month` (opcional, default mês corrente), `status` (`draft` ou `closed`) |
| `list_purchases_active`  | read  | Compras com parcelas ainda em curso — `last_installment_month >= current_month`. Filtro opcional por `card_id`. Retorna remaining installments |
| `get_purchase_history`   | read  | Todas as parcelas de uma compra específica (`purchase_id` ou `description`+`card_id`). Retorna lista de `credit_card_invoice_line` por mês  |
| `get_invoice_total`      | read  | Total da fatura de um cartão num mês (`card_id`+`reference_month`). Útil pra "quanto fechou minha fatura?"                                  |

Decisões deliberadas:

- **Slice DDD `polaris/cards/` já existe** (notes.md feature 23) — esta feature **estende** o `CardsService` com métodos novos (`list_cards`, `add_card`, `disable_card`, `list_invoices`, `list_purchases_active`, `get_purchase_history`, `get_invoice_total`). A maior parte do trabalho hoje está em `apply_invoice_parse` (ingestão); aqui são CRUD-like.
- **`add_card` valida unicidade** — schema.md tem UNIQUE em `nickname` E em `last_four_digits` (parcial, quando não nulo). Tool retorna `Result.from_fail(invalid_args, "card with nickname '...' already exists", ...)` se conflito. Validação na fronteira via repository check + commit.
- **`disable_card` não cascata** em invoices/purchases — schema.md "Cards e faturas" invariante. Ingestões antigas seguem associadas ao card_id; apenas novas linhas via auto-detect (feature 23) não vão mais resolver pra esse cartão se `active=false`. **Filtragem em `list_cards` por `active=true`** garante isso.
- **`list_invoices` discrimina `status`** — útil para o usuário pedir "minhas faturas em aberto" (`status=draft`) vs "faturas fechadas". Default sem filtro de status. Ordenado por `reference_month` desc.
- **`list_purchases_active` lida com a regra "remaining"** — `installments_total - count(invoice_lines até current_month)` ou simplesmente `last_installment_month - current_month + 1` (em meses). Decisão: usar `last_installment_month` como o "fim" e calcular remaining como `(last_installment_month - first_installment_month) - (current_month - first_installment_month) + 1`. Saída: `{id, description, monthly_value, installments_total, installments_paid, installments_remaining, total_value, last_installment_month}`.
- **`get_purchase_history` retorna lista de lines** — cada item: `{invoice_id, reference_month, installment_number, value, raw_description}`. Útil pra usuário verificar "qual era o valor original do parcelamento", checar se houve estorno, etc.
- **`get_invoice_total`**:
  - Args: `card_id` (opcional — se única, infere; se múltiplas, exige), `reference_month` (default mês corrente)
  - Retorno: `{card_id, card_nickname, reference_month, total_value, status, line_count}`
  - Se nenhum invoice no mês: `Result.from_fail(not_found, "no invoice found for card '...' in 2026-04")`
  - **Não** soma lines manualmente — usa `credit_card_invoice.total_value` (campo persistido pelo parser feature 20). Se o usuário quiser breakdown, usa `get_purchase_history` por compra.
- **Resolução de cartão por `nickname` ou `last_four_digits`** quando `card_id` não é passado — múltiplos tools aceitam isso. Helper `resolve_card(args, repo)` em `_helpers.py` da feature.
- **`add_card.brand`** valida via `CreditCardBrand` enum (já existe — visa, mastercard, amex, elo, other). Pydantic `Literal[...]` ou `Field` com enum.
- **`add_card.closing_day` opcional** — se não fornecido, `closing_day=None` (será populado na 1ª ingestão de fatura — notes.md feature 23). Schema.md permite null.
- **`disable_card` é a única tool `write` destrutiva** desta feature. Mesmo protocolo da `disable_expense_template` (feature 34).
- **Sem `update_card`** no MVP — apelido pode mudar (`nickname`), mas é raro; usuário pode `disable_card` + `add_card` se precisar. `update_card_nickname` aterrissa quando aparecer caso real.

Esta feature **não** entrega: ingestão de fatura (feature 23 já entregou — `apply_invoice_parse`), forecast de cartão liberado (feature 36 `forecast_card_freed`), debate (feature 38), tools de outros grupos.

Destrava: completa a visibilidade de cartões via chat. Permite ao usuário cadastrar cartão sem subir fatura primeiro (PRD use case 2.7 explícito).

---

## Referência nos Specs

- CLAUDE.md: "Em `polaris/tools/`: 1 arquivo por grupo de tool"; "Pydantic v2 obrigatório"; "Service não comita; entrypoint owns UoW"
- prd.md: [§5.1.5 Fatura do cartão de crédito](../../prd.md#515-fatura-do-cartão-de-crédito) (modelo invoice/purchase); [§9.2](../../prd.md#92-ingestão-recorrente--fatura-ou-extrato-mensal); [§9.6](../../prd.md#96-marcar-pagamento-via-chat--comando-conversacional-sem-arquivo) (cadastrar cartão via chat — use case 2.7 do use_cases.md)
- tools.md: [§6.2 Grupo `cards`](../../tools.md#62-grupo-cards) — lista de tools previstas
- schema.md: [`credit_card`](../../schema.md#credit_card), [`credit_card_invoice`](../../schema.md#credit_card_invoice), [`credit_card_purchase`](../../schema.md#credit_card_purchase), [`credit_card_invoice_line`](../../schema.md#credit_card_invoice_line); UNIQUE constraints em `nickname` e `last_four_digits`
- use_cases.md: §2.7 ("Cadastrar cartão direto via chat"); §5 (consulta cotidiana de fatura)

---

## Arquivos Envolvidos

**Modificar:**

- `polaris/tools/cards.py`:
  - **Substituir** stub `get_tools(context) -> []` — popular com 7 tools; `context` pode ser ignorado nesta feature
  - Manter `register_group(...)` (auto-register)
- `polaris/cards/service.py` (`CardsService`):
  - Adicionar `list_cards(*, include_inactive=False) -> list[CreditCard]`
  - Adicionar `add_card(nickname, last_four_digits, brand, closing_day=None) -> CreditCard` — valida unicidade
  - Adicionar `disable_card(card_id_or_nickname, *, confirmed, now) -> CreditCard`
  - Adicionar `resolve_card(*, card_id=None, nickname=None, last_four_digits=None) -> CreditCard` — exatamente um arg; retorna ou levanta `CardNotFoundError`/`AmbiguousCardError`
  - Adicionar `list_invoices(*, card_id=None, reference_month=None, status=None) -> list[Invoice]`
  - Adicionar `list_active_purchases(*, card_id=None, today) -> list[CreditCardPurchase]` (with computed remaining)
  - Adicionar `get_purchase_history(purchase_id_or_description, card_id=None) -> tuple[CreditCardPurchase, list[InvoiceLine]]`
  - Adicionar `get_invoice_total(*, card_id_or_nickname, reference_month=None, today) -> Invoice`
- `polaris/cards/repository.py`:
  - `CreditCardRepository`: adicionar `list_all(*, include_inactive=False)`, `find_by_nickname(nickname)`, `disable(card_id, *, now)`, `find_by_last_four(last_four)` (já existe — verificar)
  - `InvoiceRepository`: adicionar `list_by_filter(*, card_id=None, reference_month=None, status=None)`, `find_by_card_and_month(card_id, reference_month)`
  - `CreditCardPurchaseRepository`: adicionar `list_active(*, card_id=None, current_month)`, `find_by_description(card_id, description)` (case-insensitive), `get_lines(purchase_id) -> list[InvoiceLine]`
- `polaris/cards/domain/credit_card.py`:
  - Adicionar método `disable(*, now)` — muta `active=false`
  - Adicionar `is_active() -> bool`
- `polaris/cards/domain/credit_card_purchase.py`:
  - Adicionar método `installments_remaining(*, current_month: str) -> int` (calcula via `last_installment_month`)
  - Adicionar método `installments_paid(*, current_month: str) -> int`
- `polaris/cards/domain/exceptions.py`:
  - Adicionar `CardNotFoundError`, `AmbiguousCardError`, `CardAlreadyDisabledError`, `PurchaseNotFoundError`, `InvoiceNotFoundError`

**Criar:**

- `polaris/tools/_schemas/cards.py`:
  - `class ListCardsInput(BaseModel)`: `include_inactive: bool = False`
  - `class AddCardInput(BaseModel)`: `nickname: str (min_length=1, max_length=64)`, `last_four_digits: str | None = None (Field(pattern=r"^\d{4}$"))`, `brand: Literal[...]`, `closing_day: int | None = Field(default=None, ge=1, le=31)`
  - `class DisableCardInput(BaseModel)`: `card_id: str | None`, `nickname: str | None`, `confirm: bool = False`; `model_validator` exige exatamente um de `card_id`/`nickname`
  - `class ListInvoicesInput(BaseModel)`: `card_id: str | None = None`, `nickname: str | None = None`, `reference_month: str | None = None`, `status: Literal["draft", "closed"] | None = None`
  - `class ListPurchasesActiveInput(BaseModel)`: `card_id: str | None = None`, `nickname: str | None = None`
  - `class GetPurchaseHistoryInput(BaseModel)`: `purchase_id: str | None`, `description: str | None`, `card_id: str | None`, `nickname: str | None`; `model_validator` exige `purchase_id` OU (`description`+`card_id_or_nickname`)
  - `class GetInvoiceTotalInput(BaseModel)`: `card_id: str | None`, `nickname: str | None`, `reference_month: str | None = None`; exige um identificador de cartão se há mais de 1 cartão ativo
- `tests/unit/tools/test_cards_schemas.py`
- `tests/unit/cards/test_service_extensions.py`
- `tests/integration/cards/test_service_extensions.py`
- `tests/integration/tools/test_tools_cards.py`

**Não modificar:**

- `polaris/db/models/credit_card*.py` — schema já completo (feature 03 + 28)
- `migrations/` — sem migration

---

## Critérios de Aceitação

**Schemas Pydantic**

- [ ] `extra="forbid"` em todos
- [ ] `AddCardInput.last_four_digits` valida regex `^\d{4}$`; `None` aceito
- [ ] `AddCardInput.brand` em `{visa, mastercard, amex, elo, other}` (Literal)
- [ ] `AddCardInput.closing_day` validador `ge=1, le=31`
- [ ] `DisableCardInput`: exatamente um de `card_id`/`nickname`
- [ ] `ListInvoicesInput.reference_month` formato `YYYY-MM`

**Tools — `list_cards`**

- [ ] Sem args → `active=true` apenas
- [ ] `include_inactive=True` → todos
- [ ] Retorno: `Result.from_ok({"cards": [{"id", "nickname", "last_four_digits", "brand", "closing_day", "active"}, ...]})`
- [ ] Lista vazia → `Result.from_ok({"cards": []})`

**Tools — `add_card`**

- [ ] Cria cartão; retorno `Result.from_ok({"card_id": ..., "nickname": ..., "brand": ..., "closing_day": null|int})`
- [ ] `nickname` duplicado → `Result.from_fail(invalid_args, "card with nickname '...' already exists")`
- [ ] `last_four_digits` duplicado (não-null) → `Result.from_fail(invalid_args, "card with last four digits '...' already exists")`
- [ ] `closing_day=None` aceito; persiste `null`
- [ ] `closing_day=32` rejeitado por Pydantic

**Tools — `disable_card`** (destrutiva)

- [ ] `confirm=False` → `Result.from_fail(permission_denied, "you are about to disable card '<nickname>'", retry_hint=...)`
- [ ] `confirm=True` → `active=false`; retorna `Result.from_ok({"card_id": ..., "nickname": ...})`
- [ ] Cartão já inativo → `Result.from_fail(invalid_args, "card '<nickname>' is already disabled")`
- [ ] Card not found → `Result.from_fail(not_found, ...)`
- [ ] **Não** cascata — invoices/purchases mantidas intactas

**Tools — `list_invoices`**

- [ ] Sem filtros → todas as invoices ordered by `reference_month` desc; agrupar por card_id no payload (`{"by_card": {<nickname>: [invoices]}}` ou flat com `card_nickname` por linha — flat é mais simples)
- [ ] `card_id=<uuid>` → só desse cartão
- [ ] `nickname="Nubank"` → resolve via repo, depois filtra
- [ ] `reference_month="2026-04"` → só esse mês
- [ ] `status="draft"` → só draft
- [ ] Retorno por invoice: `{id, card_id, card_nickname, reference_month, closing_date, due_date, total_value, status}`
- [ ] `nickname` E `card_id` ambos populados → conflict → `Result.from_fail(invalid_args, "use either card_id or nickname, not both")`

**Tools — `list_purchases_active`**

- [ ] Lista compras com `last_installment_month >= current_month` (uso do `today` injetado)
- [ ] Filtro opcional por cartão (via id ou nickname)
- [ ] Cada item: `{purchase_id, card_id, card_nickname, description, monthly_value, total_value, installments_total, installments_paid, installments_remaining, last_installment_month, subscription_subcategory}`
- [ ] Lista vazia → `Result.from_ok({"purchases": []})`
- [ ] Ordenação por `last_installment_month` ASC (próximas a terminar primeiro)

**Tools — `get_purchase_history`**

- [ ] `purchase_id=<uuid>` → resolve direto
- [ ] `description="Notebook"` + `card_id=<uuid>` (ou `nickname`) → resolve via repo
- [ ] Múltiplos matches → `Result.from_fail(invalid_args, "ambiguous: <list>")`
- [ ] Retorno: `{purchase: {...}, lines: [{invoice_id, reference_month, installment_number, value, raw_description}, ...]}`
- [ ] `lines` ordenadas por `reference_month` ASC

**Tools — `get_invoice_total`**

- [ ] Sem `card_id`/`nickname`, **se há único cartão ativo** → resolve sozinho
- [ ] Múltiplos cartões ativos sem identificador → `Result.from_fail(invalid_args, "specify card_id or nickname (multiple active cards)")`
- [ ] `reference_month=None` → mês corrente
- [ ] No invoice no mês → `Result.from_fail(not_found, "no invoice for card '<nickname>' in 2026-04")`
- [ ] Retorno: `{card_id, card_nickname, reference_month, total_value, status, closing_date, due_date, line_count}`

**Domain extensions**

- [ ] `CreditCard.disable(now)` muta `active=false`; idempotente: levanta `CardAlreadyDisabledError` se já desativado
- [ ] `CreditCardPurchase.installments_remaining(current_month)` retorna int >= 0; calcula `(last - current) + 1` em meses; clampa a 0 quando `last < current` (passada)
- [ ] `CreditCardPurchase.installments_paid(current_month)` = `installments_total - installments_remaining`

**Tests (unit)**

- [ ] Schemas — cada validador
- [ ] `test_credit_card_disable_idempotent_raises`
- [ ] `test_purchase_installments_remaining_current_month`
- [ ] `test_purchase_installments_remaining_past`
- [ ] `test_purchase_installments_paid`

**Tests (integration)**

- [ ] `test_list_cards_excludes_inactive_by_default`
- [ ] `test_list_cards_include_inactive`
- [ ] `test_add_card_creates`
- [ ] `test_add_card_duplicate_nickname`
- [ ] `test_add_card_duplicate_last_four`
- [ ] `test_disable_card_requires_confirm`
- [ ] `test_disable_card_with_confirm`
- [ ] `test_disable_card_already_inactive`
- [ ] `test_disable_card_does_not_cascade` — invoices/purchases continuam acessíveis após disable
- [ ] `test_list_invoices_no_filter`
- [ ] `test_list_invoices_filter_by_card`
- [ ] `test_list_invoices_filter_by_status`
- [ ] `test_list_purchases_active_filters_terminated`
- [ ] `test_list_purchases_active_remaining_calculation`
- [ ] `test_get_purchase_history_by_id`
- [ ] `test_get_purchase_history_by_description`
- [ ] `test_get_purchase_history_ambiguous`
- [ ] `test_get_invoice_total_single_card_no_id`
- [ ] `test_get_invoice_total_multiple_cards_requires_id`
- [ ] `test_get_invoice_total_no_invoice`

**Convenções**

- [ ] Code em inglês
- [ ] `loguru` em logs internos; sem `print`
- [ ] Tools abrem sessão própria
- [ ] `CardsService` não comita
- [ ] Pydantic v2 em todos os schemas
- [ ] `StructuredTool.from_function` para cada tool
- [ ] Sem migration de schema
- [ ] `pytest` (suíte completa) passa
- [ ] `ruff check polaris tests` passa

---

## Fora do Escopo

- **Forecast de cartão liberado** — feature [`36_tools_forecasts`](../36_tools_forecasts/spec.md). `forecast_card_freed` lê das mesmas tabelas mas é grupo separado.
- **Re-ingestão de fatura via tool** — fora; ingestão é fluxo de upload (feature 25 + 23).
- **Update de `closing_day`** via tool dedicada — usuário pode `disable_card` + `add_card` se necessário; `closing_day` é populado pelo parser na 1ª ingestão (feature 23).
- **Update de `subscription_subcategory`** em compra — feature [`32_subscription_subcategorizer`](../32_subscription_subcategorizer/spec.md) cobre o caminho automático; correção manual via `correct_transaction_category` da feature 34 com `source_type=credit_card_invoice_line` ajusta `category` (não subcategory) — subcategory dedicada fica para iteração futura se aparecer demanda.
- **Aggregate de gastos por cartão no mês** — possível de inferir via `get_invoice_total` por cartão; agregação direta seria duplicação. Pode aterrissar como `compare_cards_invoices` se demanda emergir.
- **Tools para `long_term_commitment`** — não previstas na tools.md §6.2 nem em outras seções; commitment é metadado consultado raramente. Caso real → feature dedicada.
- **`update_card_nickname`** — fora; raro caso.
- **Detecção automática de cartão ao receber fatura** — feature 23 já cobre.
- **Soft-delete vs hard-delete** — `disable_card` é soft (active=false); hard delete fora de escopo.
- **Histórico de invoices closed antes de N meses** — `list_invoices` retorna tudo; trim por idade só se o volume virar problema.
