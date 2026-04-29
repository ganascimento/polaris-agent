# Feature 24 — statement_entry_matching

## Objetivo

Entregar o algoritmo de **persistência + dedup + matching** das transações vindas do parser de extrato (feature 21):

1. **Dedup**: `external_id` (quando disponível) ou `(occurred_at, value, description_normalized)`. Duplicatas → descartadas silenciosamente. Pendentes que viraram efetivadas → atualização in-place.
2. **Matching de débito → `fixed_expense_entry` em aberto**: para cada saída (value < 0) candidata, casa contra entries em aberto (`paid = false`) por `(value | absolute, occurred_at proximate, description compatível)`. Match → preenche `bank_transaction.entry_id` e marca `entry.paid = true` + `paid_at`.
3. **Persistência** em `bank_transaction` via upsert. Reinforça PRD: gastos pontuais não vêm do extrato (PRD §5.1.4).

A feature é **agnóstica de mês** — uma única importação de extrato pode cobrir múltiplos meses; cada `bank_transaction` é vinculada ao mês pela `occurred_at` (responsabilidade da feature 27 e features de relatório, não desta).

A feature **estende a slice `polaris/expenses/`** (introduzida pela feature 22) com:

- Novo aggregate `BankTransaction` em `polaris/expenses/domain/bank_transaction.py`
- `FixedExpenseEntry` em `polaris/expenses/domain/fixed_expense_entry.py`
- Novo domain service `polaris/expenses/domain/services/statement_matcher.py` — pure
- Novo repositório `BankTransactionRepository` em `polaris/expenses/repository.py`
- `FixedExpenseEntryRepository` em `polaris/expenses/repository.py`
- `ExpensesService.apply_statement_parse(...)`

Conforme [PRD §5.1.4](../../prd.md#514-extrato-bancário) e [schema.md "Bank transactions"](../../schema.md#bank-transactions):

- Match por `(value, occurred_at proximate, description compatível)` com tolerância de **5 dias** entre `occurred_at` e `entry.due_date`. PRD não fixa janela; documentamos esta como decisão padrão ajustável
- `description compatível` = embedding similarity ≥ 0.70 entre `transaction.description` e `entry.description` OU match exato em palavra-chave principal
- Match exclusivo: 1 transação ↔ 1 entry. Se a mesma entry já casou com outra transação na mesma execução (raro mas possível), a 2ª transação fica sem match (e gera `pending_question` opcional? — fora do escopo, apenas warning)
- Quando há > 1 entry candidata para uma transação → ambíguo → `pending_question` para feature 25

Esta feature **não pergunta no chat** (feature 25), **não classifica categoria** (feature 29 — `bank_transaction.category` fica `"other"` porque a coluna é obrigatória; classifier preenche depois), **não persiste `ingestion_log`** (feature 26).

Destrava: feature 25 (consome `pending_questions`); features de detecção de padrões (`5.3` → bloco 1.6) usam `bank_transaction`.

---

## Referência nos Specs

- CLAUDE.md: "DDD incremental"; "Slice `expenses/`" (estende); "Mapper.to_model preserva relationships"
- prd.md: [§5.1.4 Extrato bancário](../../prd.md#514-extrato-bancário) — fonte primária; dedup por `external_id` ou `(timestamp, value, description)`; pendente → efetivada como atualização in-place
- prd.md: [§9.2 Ingestão recorrente](../../prd.md#92-ingestão-recorrente--fatura-ou-extrato-mensal)
- schema.md: [`bank_transaction`](../../schema.md#bank_transaction) — UNIQUE `(external_id) WHERE external_id IS NOT NULL`; campos `entry_id` (nullable), `external_id`; invariantes "Bank transactions"; [`fixed_expense_entry`](../../schema.md#fixed_expense_entry) — `paid`, `paid_at`
- tools.md: — (consumido pelo handler do bot via feature 25; tools de leitura `expenses` na feature 34)
- use_cases.md: §3 ("Match automático de débito do extrato → fixed_expense_entry em aberto → marca paid_at")

---

## Arquivos Envolvidos

**Criar:**

- `polaris/expenses/domain/bank_transaction.py`:
  - `@dataclass class BankTransaction`: `id: UUID | None`, `occurred_at: datetime`, `value: Decimal`, `description: str`, `raw_description: str`, `category: str`, `external_id: str | None`, `entry_id: UUID | None`, `ingestion_id: UUID`
  - Métodos: `assign_to_entry(entry_id: UUID) -> None` (rejeita se já tem `entry_id`), `update_status(value: Decimal | None, description: str | None) -> bool` (para o caso pendente → efetivada — retorna se mudou), `is_outflow() -> bool` (retorna `value < 0`)
  - Validação no `__post_init__`: `value != 0`, `description` não-vazia
- `polaris/expenses/domain/fixed_expense_entry.py`:
  - `@dataclass class FixedExpenseEntry`: `id`, `template_id: UUID | None`, `reference_month: str`, `description: str`, `category: str`, `due_date: date`, `value: Decimal`, `paid: bool`, `paid_at: datetime | None`
  - Métodos: `mark_paid(at: datetime) -> bool` (idempotente — retorna `False` se já pago); `unmark()` (raro; reservado para correção)
  - Validação: `description` strip, `value > 0`, `reference_month` formato `YYYY-MM`
- `polaris/expenses/domain/services/statement_matcher.py`:
  - `@dataclass class StatementMatchDecision`: `action: Literal["new_transaction" | "update_pending" | "duplicate" | "match_to_entry" | "ambiguous_match"]`, `parsed_tx: ParsedTransaction`, `existing_tx: BankTransaction | None`, `entry_match: FixedExpenseEntry | None`, `entry_candidates: list[FixedExpenseEntry]`, `similarity_score: float | None`
  - `def plan_statement(*, parsed: list[ParsedTransaction], existing_transactions: list[BankTransaction], open_entries: list[FixedExpenseEntry], embedder: Embedder, day_window: int = 5, sim_threshold: float = 0.70, ambiguous_threshold: float = 0.55) -> list[StatementMatchDecision]`
  - **Pure function**
- `polaris/expenses/repository.py` (estender):
  - `class BankTransactionRepository`:
    - `list_for_dedup_window(*, since: datetime, until: datetime) -> list[BankTransaction]` — para dedup eficiente
    - `find_by_external_id(ext: str) -> BankTransaction | None`
    - `find_by_natural_key(occurred_at, value, description) -> BankTransaction | None`
    - `upsert(tx: BankTransaction) -> BankTransaction` (conflict target = `external_id` parcial; quando `external_id is None`, faz `save` direto via `id` e em criação faz `INSERT`)
    - `save(tx: BankTransaction) -> BankTransaction`
  - `class FixedExpenseEntryRepository`:
    - `list_open_within(*, since: date, until: date) -> list[FixedExpenseEntry]` — `paid=false AND due_date BETWEEN since AND until`
    - `find_by_id(id_) -> FixedExpenseEntry | None`
    - `save(entry) -> FixedExpenseEntry`
- `polaris/expenses/service.py` (estender):
  - `@dataclass class StatementApplyResult`: `created_transactions: list[BankTransaction]`, `updated_transactions: list[BankTransaction]`, `duplicates: int`, `entries_marked_paid: list[FixedExpenseEntry]`, `pending_questions: list[StatementPendingQuestion]`
  - `@dataclass class StatementPendingQuestion`: `kind: Literal["ambiguous_match"]`, `parsed_tx: ParsedTransaction`, `entry_candidates: list[FixedExpenseEntry]`
  - `ExpensesService` ganha:
    - `def apply_statement_parse(self, parse: StatementParseResult, *, ingestion_id: UUID, now: datetime | None = None) -> StatementApplyResult`
- `polaris/expenses/mapper.py` (estender): `BankTransactionMapper`, `FixedExpenseEntryMapper`
- `tests/unit/expenses/test_bank_transaction_domain.py`
- `tests/unit/expenses/test_fixed_expense_entry_domain.py`
- `tests/unit/expenses/test_statement_matcher.py`
- `tests/integration/expenses/test_bank_transaction_repository.py`
- `tests/integration/expenses/test_apply_statement_parse.py`

**Modificar:**

- `polaris/expenses/domain/exceptions.py` — adicionar `class InvalidBankTransactionError`, `class InvalidFixedExpenseEntryError`, `class EntryAlreadyPaidError`, `class TransactionAlreadyAssignedError`
- `polaris/expenses/__init__.py` — re-exportar novos símbolos

---

## Critérios de Aceitação

**Domain `BankTransaction`**

- [ ] `__post_init__`: `value != 0` (`InvalidBankTransactionError`); `description` strip não-vazio; `external_id` strip — `""` → `None`; `occurred_at` deve ser `datetime`
- [ ] `is_outflow() -> bool`: `value < 0`
- [ ] `assign_to_entry(entry_id)`: levanta `TransactionAlreadyAssignedError` se já tem `entry_id` diferente; idempotente se mesmo `entry_id`
- [ ] `update_status(value, description)`: atualiza in-place se diferente; retorna `True` se algum campo mudou. Usado quando pendente → efetivada

**Domain `FixedExpenseEntry`**

- [ ] `__post_init__`: `description` strip; `value > 0`; `reference_month` matches `^\d{4}-\d{2}$`
- [ ] `mark_paid(at)`: idempotente — se `paid=True`, retorna `False` sem mudar; se `False`, marca True + `paid_at = at`, retorna `True`. Sem `EntryAlreadyPaidError` (a feature considera "já pago" um happy-path do match — o usuário pode marcar manual antes do extrato chegar)
- [ ] `unmark()`: marca `paid=False`, `paid_at=None`. Levanta `InvalidFixedExpenseEntryError` se já não-pago

**Statement matcher (pure)**

- [ ] **Dedup primeiro**: para cada `parsed_tx`, busca existing por:
  - `parsed.external_id is not None` → match por `external_id`. Se encontrar com `value/description/occurred_at` diferente E `pending → True/False` mudando → `action="update_pending"`. Se idêntico → `action="duplicate"`
  - `parsed.external_id is None` → match natural key `(occurred_at exato, value exato, lower(description) exato)`. Se encontrar → `action="duplicate"`
  - Sem match → `action="new_transaction"`
- [ ] **Match-to-entry** acontece **só** para `new_transaction` ou `update_pending` quando `parsed_tx.value < 0`:
  - Filtra `open_entries` com `due_date BETWEEN occurred_at - day_window AND occurred_at + day_window` E `value == abs(parsed_tx.value)`
  - Se 0 candidatos → ação fica `new_transaction`/`update_pending` sem `entry_match`
  - Se 1 candidato → `entry_match` set; `action` segue como `new_transaction`/`update_pending` mas a tag é "match_to_entry" via `entry_match` populado
  - Se ≥ 2 candidatos: calcular sim entre `parsed.description` e cada `entry.description` via embedder
    - Top sim ≥ `sim_threshold` (0.70) e único → `entry_match`
    - Top sim ≥ `ambiguous_threshold` (0.55) e múltiplos → `action="ambiguous_match"`, `entry_candidates` populado, transação **ainda criada** (matching e persistência são independentes)
    - Caso contrário → sem `entry_match`
- [ ] Cada `entry` casa **no máximo uma vez** numa execução: planner mantém `matched_entry_ids` set; após match, entry sai do pool

**Repository**

- [ ] `BankTransactionRepository.upsert`:
  - `external_id is not None` → upsert por `external_id` (UNIQUE parcial; sqlite_where via `polaris.db.upsert.upsert` com `conflict_where=text("external_id IS NOT NULL")`)
  - `external_id is None` → INSERT direto (não há UNIQUE; dedup é responsabilidade do planner)
- [ ] `find_by_external_id`: retorna entidade ou None
- [ ] `find_by_natural_key`: query exata
- [ ] `list_for_dedup_window`: filtra por janela temporal (e.g., `[min(parsed.occurred_at) - 1d, max(parsed.occurred_at) + 1d]`) — eficiência

**Service**

- [ ] `apply_statement_parse(parse_result, ingestion_id, now)`:
  0. Exige `ingestion_id` não-nulo, porque `bank_transaction.ingestion_id` é `NOT NULL`; callers devem criar/receber um `ingestion_log` antes de chamar o service
  1. Carrega `existing` via `list_for_dedup_window` (range = `[min - 1d, max + 1d]` das `occurred_at` do parse)
  2. Carrega `open_entries` via `list_open_within(since=min_date - 5d, until=max_date + 5d)` (cobre `day_window`)
  3. Chama `plan_statement(...)`
  4. Itera decisões:
     - `duplicate` → incrementa `result.duplicates`
     - `update_pending` → `existing_tx.update_status(parsed.value, parsed.description)`; `existing_tx.assign_to_entry(entry.id)` se houve match; `repo.save`
     - `new_transaction` → cria `BankTransaction(... category="other", ingestion_id=ingestion_id)`; se `entry_match`, `assign_to_entry(entry.id)`; `repo.upsert`; **se** match-to-entry: `entry.mark_paid(now)`; `entry_repo.save`
     - `ambiguous_match` → cria transação **sem** entry_id; adiciona em `pending_questions`. Reporta uma `pending_question` por transação ambígua
  5. Logs por categoria (info)
- [ ] **Service não comita**

**Tests (unit)**

- [ ] `test_bank_transaction_post_init_rejects_zero_value`
- [ ] `test_bank_transaction_post_init_rejects_empty_description`
- [ ] `test_bank_transaction_assign_to_entry_idempotent_same_id`
- [ ] `test_bank_transaction_assign_to_entry_raises_on_change`
- [ ] `test_bank_transaction_update_status_returns_changes`
- [ ] `test_bank_transaction_is_outflow`
- [ ] `test_fixed_expense_entry_mark_paid_idempotent`
- [ ] `test_fixed_expense_entry_unmark_raises_if_already_unmarked`
- [ ] `test_statement_matcher_duplicate_via_external_id`
- [ ] `test_statement_matcher_duplicate_via_natural_key`
- [ ] `test_statement_matcher_update_pending_via_external_id`
- [ ] `test_statement_matcher_new_transaction_no_existing`
- [ ] `test_statement_matcher_match_to_entry_when_unique_candidate`
- [ ] `test_statement_matcher_no_match_when_value_mismatch`
- [ ] `test_statement_matcher_no_match_when_outside_day_window`
- [ ] `test_statement_matcher_ambiguous_when_two_candidates_close_in_sim`
- [ ] `test_statement_matcher_inflow_does_not_match_entry` — `value > 0` nunca casa entry
- [ ] `test_statement_matcher_each_entry_matched_at_most_once`

**Tests (integration)**

- [ ] `test_bank_transaction_repository_upsert_dedup_by_external_id`
- [ ] `test_bank_transaction_repository_upsert_without_external_id_inserts`
- [ ] `test_bank_transaction_repository_save_updates_in_place`
- [ ] `test_apply_statement_parse_creates_new_transactions`
- [ ] `test_apply_statement_parse_skips_duplicates_silently` — re-aplicar mesmo parse → 0 created, N duplicates
- [ ] `test_apply_statement_parse_updates_pending_to_effective` — 1ª execução com `pending=True`, 2ª com `pending=False` e mesmo `external_id` → 1 update, 0 created
- [ ] `test_apply_statement_parse_matches_outflow_to_open_entry` — entry com value 1800, due_date 28/04; transação `-1800` em 27/04 → match; `entry.paid=True`
- [ ] `test_apply_statement_parse_does_not_match_inflow`
- [ ] `test_apply_statement_parse_pending_question_when_ambiguous` — 2 entries semanticamente próximas; transação ambígua → `pending_questions` com 2 candidates; transação criada sem `entry_id`
- [ ] `test_apply_statement_parse_does_not_double_match` — 2 transações compatíveis com 1 entry → 1ª casa, 2ª fica sem entry
- [ ] `test_apply_statement_parse_attaches_ingestion_id`
- [ ] `test_apply_statement_parse_does_not_commit`
- [ ] `test_apply_statement_parse_outflow_value_sign_normalization` — `parsed.value = -1800` casa contra `entry.value = 1800` (o matcher usa `abs(parsed.value)` na comparação)
- [ ] `pytest tests/unit/expenses tests/integration/expenses` passa
- [ ] `ruff check polaris tests` passa

**Convenções**

- [ ] Domain puro
- [ ] Service não comita; não importa `Model`
- [ ] Reusa `Embedder`/`HashingEmbedder` da feature 22
- [ ] Upsert para `bank_transaction` quando `external_id` presente (chave única parcial)
- [ ] Match exclusivo: 1 transação ↔ 1 entry

---

## Fora do Escopo

- **Confirmação no chat** para `pending_questions` — feature [`25_ingestion_inline_confirmation`](../25_ingestion_inline_confirmation/spec.md)
- **`ingestion_log`** — feature [`26_ingestion_log`](../26_ingestion_log/spec.md)
- **Classificação de `bank_transaction.category`** — feature 29 (preenche depois; até lá, novas transações usam `"other"`)
- **Ingestão de gastos pontuais via chat** ("vou pagar IPVA 850 dia 25") — feature do bloco 1.4 (`tools_expenses` 34); aqui não cria entry pontual via extrato (PRD §5.1.4 explícito: extrato gera `bank_transaction`, gastos pontuais via chat criam `fixed_expense_entry`)
- **Match contra `credit_card_purchase`** quando o extrato debita a fatura — fora; o pagamento da fatura aparece como uma `bank_transaction` única (saída) e não casa contra purchase específica. Análise de "quanto você pagou de fatura" é responsabilidade de `tools_cards`/`tools_forecasts`
- **Detecção de "transferência interna"** entre contas — fora do MVP
- **Rebalanceamento de match** quando a 2ª execução muda a decisão (ex.: usuário marcou pago manual antes do extrato) — assumimos `mark_paid` idempotente; o caso degenerado fica registrado em notes
- **Tradução de pending_questions** — feature 42
