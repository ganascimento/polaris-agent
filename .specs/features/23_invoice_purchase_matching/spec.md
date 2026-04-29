# Feature 23 — invoice_purchase_matching

## Objetivo

Entregar o algoritmo de **matching e persistência** das linhas de fatura recebidas da feature [`20_parser_invoice`](../20_parser_invoice/spec.md). Para cada `ParsedInvoiceLine`, decide:

1. **Mesma compra** que uma `credit_card_purchase` existente (parcela em outro mês) → cria `credit_card_invoice_line` ligada à compra existente, atualiza `last_installment_month` se mudou.
2. **Compra nova** → cria `credit_card_purchase` + `credit_card_invoice_line`.
3. **Ambíguo** (vários candidatos próximos ou cartão não detectado) → adiciona em `pending_questions` para feature 25.

A feature **opera dentro da slice DDD `polaris/cards/`** já entregue como exemplar — estende `CardsService` com `apply_invoice_parse(parse_result, ...)` e adiciona `CreditCardPurchaseRepository` ao lado do `InvoiceRepository` existente. **Reusa a invariante** ([schema.md](../../schema.md#chaves-únicas-constraints)): `UNIQUE (card_id, lower(description), installments_total, first_installment_month)` em `credit_card_purchase`. Pipeline de matching segue [PRD §5.1.5](../../prd.md#515-fatura-do-cartão-de-crédito):

1. **Resolução do cartão**: parser entrega `last_four_digits`. Service consulta `CreditCardRepository.find_by_last_four(last4)`. Se `None`, **fallback heurístico**: ainda não pergunta no chat aqui — devolve `pending_question` com `kind="card_not_found"` para feature 25 resolver. Se múltiplos, idem.
2. **Persistência do header `credit_card_invoice`** com `status=draft` e UNIQUE `(card_id, reference_month)` — upsert.
3. **Populamento de `credit_card.closing_day`**: se ainda for `NULL` e `parsed.header.closing_date` foi extraído, popular agora ([schema.md "Cartões e faturas" invariantes](../../schema.md#cartões-e-faturas)).
4. **Matching por linha** contra `credit_card_purchase`:
   - **Match exato** por `(card_id, lower(description), installments_total, first_installment_month)`. `first_installment_month = reference_month - (installment_current - 1)` (calculado).
   - **Fallback fuzzy** via `Embedder` (reusa `polaris/expenses/_embeddings.py` da feature 22) sobre purchases existentes do mesmo `(card_id, installments_total)`: top sim ≥ 0.85 com margem 0.05 → match; ≥ 0.70 → ambiguous.
   - Sem match → cria nova compra.
5. **Idempotência de re-upload** ([PRD §5.1.5](../../prd.md#515-fatura-do-cartão-de-crédito) "fatura `draft` aceita merge"): UNIQUE `(invoice_id, purchase_id, installment_number)` em `credit_card_invoice_line` garante idempotência via upsert.
6. **`status=closed` ainda aceita merge** ([schema.md invariantes](../../schema.md#cartões-e-faturas)) — o algoritmo aplica os mesmos passos, sem distinção; controllers/jobs externos decidem o `status`.

A feature **não persiste** `ingestion_log` (feature 26 fornece o helper; entrypoint encadeia), **não pergunta no chat** (feature 25), **não classifica categoria** (feature 29). Não fecha fatura por data (feature 50). Atualiza `last_installment_month` da compra agregada quando ele muda — relevante para a previsão futura.

Destrava: feature 25 (consome `pending_questions`); features que dependem de `cards/` slice madura (35 `tools_cards`, 50 `invoice_closing_job`).

---

## Referência nos Specs

- CLAUDE.md: "Slice DDD exemplar: `polaris/cards/`" (reusa); "Camadas — controller/service/domain/repository"; "Anti-padrões"; "Mapper.to_model preserva relationships"
- prd.md: [§5.1.5 Fatura do cartão de crédito](../../prd.md#515-fatura-do-cartão-de-crédito) — fonte primária; auto-detecção `last_four`; fallback `closing_day`; matching de parcelas (normalização → embeddings → ambíguo); merge em `closed`; previsão via `last_installment_month`
- prd.md: [§9.2 Ingestão recorrente](../../prd.md#92-ingestão-recorrente--fatura-ou-extrato-mensal)
- schema.md: [`credit_card`](../../schema.md#credit_card) (`closing_day`), [`credit_card_invoice`](../../schema.md#credit_card_invoice) (UNIQUE `(card_id, reference_month)`), [`credit_card_purchase`](../../schema.md#credit_card_purchase) (UNIQUE `(card_id, lower(description), installments_total, first_installment_month)`), [`credit_card_invoice_line`](../../schema.md#credit_card_invoice_line) (UNIQUE `(invoice_id, purchase_id, installment_number)`); seção "Padrão de persistência por chave única"; invariantes "Cartões e faturas"
- tools.md: — (consumido pelo handler do bot via feature 25; tools `cards` na feature 35)
- use_cases.md: §3 ("Upload de fatura", "Auto-detecção do cartão", "Fatura nasce como draft", "Re-upload consolida", "Matching de parcelas → `credit_card_purchase`")

---

## Arquivos Envolvidos

**Criar:**

- `polaris/cards/domain/credit_card.py`:
  - `@dataclass class CreditCard`: `id`, `nickname`, `last_four_digits`, `brand: CardBrand`, `closing_day: int | None`, `active: bool`
  - Métodos: `set_closing_day(day: int) -> bool` (retorna se mudou; só seta se `None`); validação no `__post_init__`
- `polaris/cards/domain/credit_card_purchase.py`:
  - `@dataclass class CreditCardPurchase`: `id`, `card_id`, `description`, `purchase_date`, `total_value`, `monthly_value`, `installments_total`, `first_installment_month`, `last_installment_month`, `subscription_subcategory`
  - Métodos: `update_last_installment_month(new: str) -> bool` (retorna se mudou); validação `installments_total >= 1`, `installment_current 1..installments_total` (no construtor não — vem só da linha parseada)
- `polaris/cards/domain/services/invoice_matcher.py`:
  - `@dataclass class MatchDecision`: `action: Literal["create_purchase", "match_purchase", "ambiguous"]`, `parsed_line: ParsedInvoiceLine`, `existing_purchase: CreditCardPurchase | None`, `candidates: list[CreditCardPurchase]`, `similarity_score: float | None`, `first_installment_month: str`
  - `def match_invoice_lines(*, parsed_lines: list[ParsedInvoiceLine], reference_month: str, card_id: UUID, existing_purchases: list[CreditCardPurchase], embedder: Embedder, fuzzy_threshold=0.85, ambiguous_threshold=0.70, margin=0.05) -> list[MatchDecision]`
  - **Função pura** — recebe purchases já filtradas por `card_id`
- `polaris/cards/repository.py` (estender):
  - Adicionar `class CreditCardRepository`: `find_by_last_four(four: str) -> list[CreditCard]`, `find_by_id(id) -> CreditCard | None`, `save(card) -> CreditCard`, `upsert(card) -> CreditCard` (pelo nickname)
  - Adicionar `class CreditCardPurchaseRepository`:
    - `list_by_card_and_installments(card_id, installments_total) -> list[CreditCardPurchase]`
    - `find_exact(card_id, description, installments_total, first_installment_month) -> CreditCardPurchase | None`
    - `upsert(purchase) -> CreditCardPurchase` (conflict target = UNIQUE 4-tuple)
    - `save(purchase) -> CreditCardPurchase`
  - Adicionar `class CreditCardInvoiceRepository.upsert_invoice_line(line) -> CreditCardInvoiceLine` (conflict target `(invoice_id, purchase_id, installment_number)`); o repo `Invoice` da feature exemplar precisa ganhar esse método. Confirmar arquivo `polaris/cards/repository.py` atual.
- `polaris/cards/mapper.py` (estender): adicionar `CreditCardMapper`, `CreditCardPurchaseMapper`. `CreditCardInvoiceLineMapper` já deve existir do exemplar.
- `polaris/cards/service.py` (estender):
  - `class CardsService` ganha:
    - `def apply_invoice_parse(self, parse: InvoiceParseResult, *, ingestion_id: UUID, now: datetime | None = None) -> InvoiceApplyResult`
  - `@dataclass class InvoiceApplyResult`: `invoice: CreditCardInvoice | None`, `created_purchases: list[CreditCardPurchase]`, `matched_purchases: list[CreditCardPurchase]`, `created_lines: list[CreditCardInvoiceLine]`, `pending_questions: list[InvoicePendingQuestion]`, `card_closing_day_set: bool`
  - `@dataclass class InvoicePendingQuestion`: `kind: Literal["card_not_found" | "card_ambiguous" | "ambiguous_match"]`, `parsed_line: ParsedInvoiceLine | None`, `candidates: list` (CreditCard ou CreditCardPurchase), `parse_header: ParsedInvoiceHeader | None`
- `tests/unit/cards/test_credit_card_domain.py`
- `tests/unit/cards/test_credit_card_purchase_domain.py`
- `tests/unit/cards/test_invoice_matcher.py`
- `tests/integration/cards/test_credit_card_repository.py`
- `tests/integration/cards/test_credit_card_purchase_repository.py`
- `tests/integration/cards/test_apply_invoice_parse.py`

**Modificar:**

- `polaris/cards/domain/exceptions.py` — adicionar `class InvalidCreditCardError`, `class InvalidPurchaseError`, `class CardClosingDayAlreadySetError`
- `polaris/cards/__init__.py` — re-exportar novos símbolos
- `polaris/db/enums.py` — adicionar `CardBrand` se não existir (`visa | mastercard | amex | elo | other`)

---

## Critérios de Aceitação

**Domínio**

- [ ] `CreditCard.__post_init__`: `nickname` strip não-vazio; se `last_four_digits` não-null, exatamente 4 dígitos
- [ ] `CreditCard.set_closing_day(day)`: levanta `CardClosingDayAlreadySetError` se já populado e diferente; idempotente (mesmo valor não levanta)
- [ ] `CreditCardPurchase.__post_init__`: validações `installments_total >= 1`, `monthly_value > 0`, `total_value > 0`, `description` strip não-vazio, `first_installment_month <= last_installment_month`
- [ ] `CreditCardPurchase.update_last_installment_month(new)`: retorna `True` se mudou
- [ ] **Domain puro** — sem ORM/framework imports

**Matcher (domain service)**

- [ ] `match_invoice_lines` calcula `first_installment_month = reference_month - (installment_current - 1)` (months) por linha
- [ ] **Match exato**: `existing` com mesmo `card_id`, `lower(description) == lower(parsed.description)`, `installments_total`, `first_installment_month` → `action="match_purchase"`
- [ ] **Fuzzy match**: filtra `existing` por `(card_id, installments_total, first_installment_month)`; calcula embedding cosine entre descrições; top sim `>= fuzzy_threshold` com margem `>= margin` → `action="match_purchase"`; `>= ambiguous_threshold` → `action="ambiguous"` com `candidates`
- [ ] Sem match → `action="create_purchase"`
- [ ] Pure function — sem I/O, sem session

**Resolução do cartão (service)**

- [ ] `apply_invoice_parse` primeiro resolve `card_id`:
  - `parse.header.last_four_digits is None` → `pending_question` com `kind="card_not_found"`. **Aborta processamento**: retorna `InvoiceApplyResult` com 1 pending_question e nenhuma persistência (header + linhas dependem de `card_id`)
  - `last4` populado: `CreditCardRepository.find_by_last_four(last4)`:
    - 0 cartões → `pending_question(kind="card_not_found", parse_header=parse.header)`. Aborta
    - 1 cartão → segue
    - >1 cartões → `pending_question(kind="card_ambiguous", candidates=cards, parse_header=parse.header)`. Aborta

**Persistência (após resolução)**

- [ ] `ingestion_id` é obrigatório no caminho que persiste fatura, porque `credit_card_invoice.ingestion_id` é `NOT NULL`; callers devem criar/receber um `ingestion_log` antes de chamar o service
- [ ] Persiste `CreditCardInvoice` via upsert por `(card_id, reference_month)`. Se já existe e `status=closed`, mantém status (PRD permite merge); demais campos atualizados (`closing_date`, `due_date`, `total_value`, `ingestion_id`)
- [ ] **Closing day backfill**: se `card.closing_day is None` e `parse.header.closing_date is not None`, chama `card.set_closing_day(parse.header.closing_date.day)` e persiste. Marca `result.card_closing_day_set = True`. Se já populado e diferente, **mantém o existente** (não levanta erro — apenas loga `warning`)
- [ ] Para cada `MatchDecision`:
  - `match_purchase` → `purchase.update_last_installment_month(parsed.last_installment_month)` se mudou; `repo.save(purchase)`. Inserir `CreditCardInvoiceLine(invoice_id=invoice.id, purchase_id=purchase.id, installment_number=parsed.installment_current, value=parsed.value, raw_description=parsed.raw_description)` via upsert (idempotente em re-upload)
  - `create_purchase` → cria `CreditCardPurchase` com `total_value = parsed.value * parsed.installments_total` (estimativa pela parcela atual; revisada em outras parcelas), `monthly_value = parsed.value`, `purchase_date = first_installment_month + dia_1` (placeholder; ajustável), `subscription_subcategory=None`. `repo.upsert(purchase)`. Insere line
  - `ambiguous` → adiciona em `result.pending_questions`. **Não cria** purchase nem line (espera resolução)
- [ ] Service **não comita** — entrypoint decide

**Re-upload (idempotência)**

- [ ] Re-uploadar a mesma fatura **não duplica**: `credit_card_invoice` upsert por `(card_id, reference_month)`; `credit_card_purchase` upsert por `(card_id, lower(description), installments_total, first_installment_month)`; `credit_card_invoice_line` upsert por `(invoice_id, purchase_id, installment_number)`
- [ ] Quando re-uploadar com **`value` diferente** numa linha (estorno parcial?), o upsert atualiza `value` da line (último upload vence — comportamento simples; documenta em notes.md)

**Tests (unit)**

- [ ] `test_credit_card_post_init_validates_last_four`
- [ ] `test_credit_card_set_closing_day_idempotent_same_value`
- [ ] `test_credit_card_set_closing_day_raises_on_change`
- [ ] `test_credit_card_purchase_post_init_validations`
- [ ] `test_credit_card_purchase_update_last_installment`
- [ ] `test_matcher_create_when_no_match`
- [ ] `test_matcher_match_purchase_via_exact`
- [ ] `test_matcher_match_purchase_via_fuzzy`
- [ ] `test_matcher_ambiguous_when_candidates_close`
- [ ] `test_matcher_filters_by_card_id` — purchases de outro `card_id` não consideradas
- [ ] `test_matcher_filters_by_installments_total` — purchases de outro total não consideradas
- [ ] `test_matcher_first_installment_month_calculation` — `reference_month=2026-05`, `installment_current=3` → `first_installment_month=2026-03`
- [ ] `test_matcher_at_sight_purchase_first_equals_last` — `installments_total=1`, `installment_current=1`, `reference_month=2026-05` → `first=2026-05`, `last=2026-05`

**Tests (integration)**

- [ ] `test_credit_card_repository_find_by_last_four_returns_all_matches` — 2 cartões com mesmos 4 dígitos retornados
- [ ] `test_credit_card_repository_find_by_last_four_none_when_no_match`
- [ ] `test_credit_card_purchase_repository_upsert_idempotent` — upsert 2× → 1 row
- [ ] `test_credit_card_purchase_repository_upsert_updates_existing`
- [ ] `test_apply_invoice_parse_creates_purchases_for_new_invoice`
- [ ] `test_apply_invoice_parse_matches_existing_purchase_for_subsequent_installment`
- [ ] `test_apply_invoice_parse_re_upload_does_not_duplicate` — upload 2× mesma fatura → mesmo número de purchases, lines, invoice
- [ ] `test_apply_invoice_parse_pending_question_when_card_not_found` — `last4` não bate; resultado tem `pending_questions` com `kind="card_not_found"`; **0** purchases, 0 lines, 0 invoice persistidos
- [ ] `test_apply_invoice_parse_pending_question_when_card_ambiguous` — 2 cartões com mesmos 4 dígitos
- [ ] `test_apply_invoice_parse_pending_question_when_match_ambiguous` — 2 purchases muito próximas no embedding
- [ ] `test_apply_invoice_parse_populates_card_closing_day_when_null`
- [ ] `test_apply_invoice_parse_does_not_overwrite_existing_closing_day`
- [ ] `test_apply_invoice_parse_updates_last_installment_month_on_match`
- [ ] `test_apply_invoice_parse_does_not_commit` — fixture session; service; rollback; query → 0 rows
- [ ] `test_apply_invoice_parse_status_draft_for_new_invoice`
- [ ] `test_apply_invoice_parse_preserves_status_closed_on_re_upload` — 2ª aplicação não muda `closed` → `draft`
- [ ] `pytest tests/unit/cards tests/integration/cards` passa
- [ ] `ruff check polaris tests` passa

**Convenções**

- [ ] Domain puro
- [ ] Service não comita
- [ ] Service não importa `Model`
- [ ] Repository converte ORM ↔ entidade via Mapper
- [ ] Upsert para todas as 3 chaves únicas envolvidas
- [ ] `Decimal` em monetários

---

## Fora do Escopo

- **Confirmação no chat** para `pending_questions` — feature [`25_ingestion_inline_confirmation`](../25_ingestion_inline_confirmation/spec.md)
- **Persistência em `ingestion_log`** — feature [`26_ingestion_log`](../26_ingestion_log/spec.md). Aqui só recebemos `ingestion_id`; por causa da FK obrigatória, testes/entrypoints devem criar a linha de auditoria antes de persistir fatura.
- **Job diário de fechamento de fatura** (`status: draft → closed`) — feature [`50_invoice_closing_job`](../../state.md)
- **Classificação de categoria por linha** — feature 29
- **Cadastro de cartão via chat** — feature do bloco 1.4 (`tools_cards`, feature 35); aqui não cadastramos cartão novo automaticamente — só perguntamos por uma `pending_question`
- **Atribuição de `subscription_subcategory`** em purchases — feature [`32_subscription_subcategorizer`](../../state.md)
- **Recálculo de `total_value`** quando recebermos parcelas adicionais com `value` divergente — fora do MVP. `total_value = monthly_value * installments_total` é estimativa preservada na criação; revisão fica para iteração futura
- **Estorno explícito** (linhas com `value < 0`) — fora; PRD trata "merge retroativo" mas não detalha; assumimos que extorno aparece como nova linha de fatura e o usuário corrige depois
- **Detecção de quem é "fatura à vista"** vs. "parcelada" — não há diferença no schema; `installments_total=1` cobre ambas
