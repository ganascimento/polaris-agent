# Tasks — Feature 28: taxonomy_enum

## Antes de Começar

Leia antes de escrever qualquer linha:

- `.specs/features/28_taxonomy_enum/spec.md`
- `CLAUDE.md`:
  - "Convenções de código / Convenções de nomenclatura"
  - "Exceção: enums ficam centralizados em `polaris/db/enums.py`"
  - "Alembic — toda alteração de schema ganha migration alongside"; "render_as_batch=True"
  - "DDD incremental — orchestration/adapter slice (`classification/`) só ganha service.py + helpers"
- `.specs/prd.md` [§5.2.1 Taxonomia](../../prd.md#521-taxonomia) e [§5.2.2 Notas de design](../../prd.md#522-notas-de-design) — fonte primária dos 11 valores e regras
- `.specs/schema.md` — colunas `category` em `fixed_expense_template`, `fixed_expense_entry`, `bank_transaction`; gap em `credit_card_purchase`
- `polaris/db/enums.py` — padrão dos enums existentes (`StrEnum`, lowercase, sem aspas duplas)
- `polaris/db/models/credit_card_purchase.py` — model atual (sem `category`)
- `polaris/cards/domain/` — verificar como purchases são modeladas (a feature 23 entregou a slice; `domain/purchase.py` ou similar)
- `polaris/cards/mapper.py`, `polaris/cards/repository.py` — para incluir `category` no roundtrip
- `migrations/versions/0001_initial_schema.py`, `migrations/versions/0002_authorized_user.py` — padrão de migration

Não ler:

- Specs 29-32 (consumidoras)
- Specs do bloco 1.4+ (`tools_expenses` futura — consumidora indireta)

---

## Plano de Execução

TDD aplica — há lógica de coerção, validação de domínio, e migration com backfill.

- **Grupo 1 — testes** (sequencial, **pausa para aprovação**): unit + integration.
- **Grupo 2 — enum + helpers de taxonomia** (paralelo com 3): muda `polaris/db/enums.py` + cria `polaris/classification/taxonomy.py`. Sem dep em DB.
- **Grupo 3 — migration + model + slice cards** (paralelo com 2): adiciona `category` em `credit_card_purchase` (model + migration), estende slice `polaris/cards/`. Depende do enum só para nomes; usa string literal `"other"` no DB e converte no domain via `coerce_category`. Pode rodar paralelo desde que não importe `TransactionCategory` antes do grupo 2 mergear — usar string literal no migration evita o acoplamento.

---

### Grupo 1 — Testes (um agente)

**Tarefa:** escrever testes — sem implementar.

1. Estrutura:
   - `tests/unit/classification/__init__.py` (vazio)
   - `tests/unit/classification/test_taxonomy.py`
   - `tests/integration/classification/__init__.py` (vazio)
   - `tests/integration/classification/test_taxonomy_migration.py`
   - Estender `tests/integration/cards/test_*.py` (existentes da feature 23) com casos de `category`. Verificar primeiro como a slice está organizada — não duplicar fixtures.

2. Cobertura conforme spec.md "Tests (unit)" e "Tests (integration)". Em particular:
   - Asserir ordem dos 11 membros (lista literal); rejeitar reordenação acidental
   - `coerce_category` com 6 cenários: válido, None, vazio, inválido (uppercase), inválido (random string), default custom
   - `category_descriptions()` cobre os 11; valores não-vazios; chaves são exatamente os 11 membros
   - Migration: coluna existe com `nullable=False`, `default="other"`; insert sem `category` → `"other"`; roundtrip com categoria explícita preserva valor
   - Domain: `__post_init__` rejeita inválida; aceita default

3. Ao escrever os tests de migration, **importar `polaris.db.engine` via referência ao módulo** (`from polaris.db import engine as _engine_module`) — padrão `cli_db` patch das features 18-21. Para integration que precisa de engine fresh com migration aplicada, usar a fixture `integration_db_engine` existente.

4. **Parar após criar testes.** Aguardar aprovação.

---

### Grupo 2 — Enum + helpers (um agente, paralelo com 3, após aprovação)

**Tarefa:** adicionar `TransactionCategory` ao enum centralizado e criar `polaris/classification/taxonomy.py`.

1. Estender `polaris/db/enums.py`:
   ```python
   class TransactionCategory(StrEnum):
       housing = "housing"
       food = "food"
       transport = "transport"
       health = "health"
       education = "education"
       leisure_and_personal = "leisure_and_personal"
       subscriptions = "subscriptions"
       debt_and_interest = "debt_and_interest"
       income = "income"
       investments = "investments"
       other = "other"
   ```
   Ordem segue PRD §5.2.1 — não reordenar.

2. Criar `polaris/classification/taxonomy.py`:
   ```python
   from polaris.db.enums import TransactionCategory


   TAXONOMY_VERSION: int = 1


   def is_valid_category(value: str) -> bool:
       if not isinstance(value, str) or not value:
           return False
       return value in TransactionCategory.__members__.values() or value in {
           m.value for m in TransactionCategory
       }


   def coerce_category(
       value: str | None,
       *,
       default: TransactionCategory = TransactionCategory.other,
   ) -> TransactionCategory:
       if value is None or value == "":
           return default
       try:
           return TransactionCategory(value)
       except ValueError:
           valid = sorted(m.value for m in TransactionCategory)
           raise ValueError(
               f"unknown category: {value!r} (valid: {valid})"
           ) from None


   def category_descriptions() -> dict[TransactionCategory, str]:
       return {
           TransactionCategory.housing: "rent, mortgage, condo fees, utilities (power/water/gas/internet)",
           TransactionCategory.food: "groceries, restaurants, delivery, bakery",
           TransactionCategory.transport: "fuel, ride-hailing, public transit, vehicle maintenance, vehicle taxes",
           TransactionCategory.health: "health insurance, pharmacy, medical appointments, exams",
           TransactionCategory.education: "schools, universities, courses, books, certifications",
           TransactionCategory.leisure_and_personal: "travel, bars, cinema, events, clothing, beauty, hobbies",
           TransactionCategory.subscriptions: "streaming, gym, SaaS, news subscriptions, app subscriptions",
           TransactionCategory.debt_and_interest: "interest on revolving credit, late fees, bank charges",
           TransactionCategory.income: "salary, freelance income, refunds, reimbursements",
           TransactionCategory.investments: "deposits to investments, withdrawals, yields, financial applications",
           TransactionCategory.other: "fallback when nothing else fits clearly (should be rare)",
       }
   ```
   `is_valid_category` simplificada — pode ficar como `return value in {m.value for m in TransactionCategory}`. A versão acima existe só para clareza; refatorar pra one-liner.

3. Criar `polaris/classification/__init__.py`:
   ```python
   from polaris.classification.taxonomy import (
       TAXONOMY_VERSION,
       category_descriptions,
       coerce_category,
       is_valid_category,
   )
   from polaris.db.enums import TransactionCategory

   __all__ = [
       "TAXONOMY_VERSION",
       "TransactionCategory",
       "category_descriptions",
       "coerce_category",
       "is_valid_category",
   ]
   ```

4. Validar:
   - `pytest tests/unit/classification/test_taxonomy.py -v` passa

---

### Grupo 3 — Migration + model + slice cards (um agente, paralelo com 2, após aprovação)

**Tarefa:** adicionar `category` em `credit_card_purchase` no model + migration + slice DDD.

1. Estender `polaris/db/models/credit_card_purchase.py`:
   ```python
   category: Mapped[str] = mapped_column(
       String, nullable=False, default="other", server_default="other",
   )
   ```
   Posicionar logo após `last_installment_month` para preservar ordem semântica. Não trocar tipo de outras colunas.

2. Criar `migrations/versions/0003_credit_card_purchase_category.py`:
   ```python
   """credit_card_purchase.category column

   Revision ID: 0003
   Revises: 0002
   Create Date: <agora>
   """

   from collections.abc import Sequence

   import sqlalchemy as sa
   from alembic import op


   revision: str = "0003"
   down_revision: str | Sequence[str] | None = "0002"
   branch_labels: str | Sequence[str] | None = None
   depends_on: str | Sequence[str] | None = None


   def upgrade() -> None:
       with op.batch_alter_table("credit_card_purchase") as batch:
           batch.add_column(
               sa.Column(
                   "category",
                   sa.String(),
                   nullable=False,
                   server_default="other",
               )
           )


   def downgrade() -> None:
       with op.batch_alter_table("credit_card_purchase") as batch:
           batch.drop_column("category")
   ```
   `add_column` com `server_default="other"` em `batch_alter_table` cobre rows existentes — SQLite preenche com o default; não precisa de `op.execute("UPDATE ...")` separado. Verificar com test integration.

3. Estender slice `polaris/cards/`:
   - `polaris/cards/domain/credit_card_purchase.py`:
     - Adicionar `category: str = "other"` ao dataclass `CreditCardPurchase`
     - Atenção à regra de dataclasses: no arquivo atual `subscription_subcategory` ainda não tem default, então não coloque `category` (com default) antes dele. Opções válidas: posicionar `category` depois de `subscription_subcategory`, ou tornar `subscription_subcategory: SubscriptionSubcategory | None = None`
     - No `__post_init__` (criar se não existir):
       ```python
       from polaris.classification.taxonomy import coerce_category

       coerce_category(self.category)  # raises if invalid; we keep string for ORM compat
       ```
       (Não convertemos a entidade pra enum — coluna é `String` — apenas validamos que a string é canônica.)
   - `polaris/cards/mapper.py` (`PurchaseMapper`/`CreditCardPurchaseMapper`):
     - Incluir `category` no `to_entity` e `to_model`
     - Verificar a convenção da slice: alguns mappers usam `Mapper[ModelType, EntityType]` genérico com lista explícita de campos
   - `polaris/cards/repository.py` (`CreditCardPurchaseRepository.upsert`):
     - **Preservar `category` existente em re-upload** quando `existing.category != "other"`. Antes de chamar `CreditCardPurchaseMapper.to_model(purchase, row=existing)`, sobrescrever `purchase.category = existing.category` se `existing.category != "other"`. Documentar no docstring + nota em `notes.md`

4. Re-exportar `Purchase`/`CreditCardPurchase` do `polaris/cards/__init__.py` se já não estiver — testes vão importar.

5. Validar:
   - `pytest tests/integration/classification/test_taxonomy_migration.py -v` passa
   - `pytest tests/integration/cards -v` passa (regressão)
   - `pytest tests/integration/db/test_alembic_drift.py -v` passa
   - `pytest` (suíte completa) passa
   - `ruff check polaris tests migrations` passa

**Convenções obrigatórias:**

- Code em inglês
- `Decimal` em monetários
- Sem `Base.metadata.create_all` em migration posterior à 0001
- `batch_alter_table` para SQLite
- Service não comita; entrypoint comita (CLAUDE.md UoW)

---

## Condição de Conclusão

- Todos os critérios de aceitação do `spec.md` satisfeitos.
- `pytest tests/unit/classification tests/integration/classification tests/integration/cards tests/integration/db` passa.
- `pytest` (suíte completa) passa.
- `ruff check polaris tests migrations` passa.
- Atualizar `.specs/state.md`: `28_taxonomy_enum` → `concluida`.
- Registrar em `.specs/notes.md`:
  - **`TransactionCategory` mora em `polaris/db/enums.py`; helpers em `polaris/classification/taxonomy.py`.** Slice classification começou como orchestration/adapter (sem `domain/`), só helpers + future service da feature 29.
  - **`category` é `String` no DB, não `SQLEnum`.** Validação na fronteira via `coerce_category`. Razão: schema.md tipa colunas como `string`, taxonomia pode evoluir (PRD §5.2.2).
  - **`credit_card_invoice_line.category` não existe no schema.** PRD §9.7 será reinterpretado pela feature 34 — `correct_transaction_category` com `source_type=credit_card_invoice_line` resolve `purchase_id` e atualiza `credit_card_purchase.category`.
  - **Re-upload de fatura preserva `category` se `existing.category != "other"`** — feature 23 entrega purchases com `"other"`; feature 29 substitui por valor real; re-upload não desfaz. Documentado em `polaris/cards/repository.py` (ou onde residir o upsert).
  - **`TAXONOMY_VERSION = 1`** — placeholder para invalidação futura de cache (feature 30 ignora; fica como contrato implícito).
