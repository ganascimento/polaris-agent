# Feature 28 — taxonomy_enum

## Objetivo

Entregar a **taxonomia canônica de categorias** da Polaris como enum Python, fixando os 11 valores de [PRD §5.2.1](../../prd.md#521-taxonomia) (`housing | food | transport | health | education | leisure_and_personal | subscriptions | debt_and_interest | income | investments | other`). Toda transação ingerida (linha de extrato, item de fatura, gasto fixo) é classificada em **um** desses valores; sem isso o classificador (feature 29), o cache (feature 30), o few-shot (feature 31) e os agregadores (`get_spend_by_category`, alertas de gasto por categoria) não têm vocabulário comum.

A feature **não é só "criar enum"**: ela também (a) **fecha um gap do schema** adicionando `category` em `credit_card_purchase` — atualmente compras parceladas não carregam categoria embora o PRD §5.2.1 declare "item de fatura é classificado", e a categoria é uma propriedade da **compra original** (todas as parcelas herdam), não da `credit_card_invoice_line` (essa é puro registro de parcela); (b) provê **helpers de validação** que outros módulos (parsers, classifier, tools) chamam ao gravar `category` em colunas string, garantindo que valores fora da taxonomia sejam rejeitados na fronteira.

Decisões deliberadas:

- **`category` permanece como `String` no DB** (não `SQLEnum`) em todas as 4 tabelas que carregam categoria (`fixed_expense_template`, `fixed_expense_entry`, `bank_transaction`, `credit_card_purchase`) — alinhado com [`schema.md`](../../schema.md) que tipa essas colunas como `string`. **Validação acontece na aplicação**: enum existe para o domínio Python e helpers de validação rejeitam strings fora da taxonomia antes do persist. Razão: trocar pra `SQLEnum` em colunas já populadas (features 19/22/23/24) força migration de tipo + risco de dados legados; e a flexibilidade de `String` é útil quando a taxonomia evoluir (PRD §5.2.2 explicita "se crescer, evoluímos para 2 níveis").
- **`credit_card_invoice_line.category` NÃO existe** — apesar de PRD §9.7 mencionar "atualiza a categoria da linha correspondente (`credit_card_invoice_line.category` ou linha equivalente do extrato)", `schema.md` lista `credit_card_invoice_line` apenas com `id, invoice_id, purchase_id, installment_number, value, raw_description` (sem `category`). A leitura correta é que **a categoria mora na `credit_card_purchase`** (todas as parcelas da mesma compra herdam a mesma categoria — natureza da compra, não da parcela). PRD §9.7 será reinterpretado pela feature 34 (`tools_expenses`) na implementação do `correct_transaction_category`: para `source_type=credit_card_invoice_line`, a tool resolve `purchase_id` e atualiza `credit_card_purchase.category`.
- **Default `"other"`** em todas as colunas `category` quando o classificador ainda não rodou. Já é o que features 19/22/23/24 vêm fazendo (templates/entries/bank_transactions criados com `category="other"`); esta feature adiciona o mesmo default em `credit_card_purchase` via migration.

Esta feature **não** classifica nada (feature 29), **não** persiste no cache (feature 30), **não** modifica nenhum classificador existente. Entrega apenas: enum + coluna `category` em `credit_card_purchase` + helpers de validação.

Destrava: features 29 (consumirá o enum como structured output), 30 (cache valida `category` contra a taxonomia), 31 (few-shot consulta cache que carrega valores válidos), 32 (subcategorizer só roda quando `category == "subscriptions"`), 34 `tools_expenses` (`get_spend_by_category` agrupa por enum, `correct_transaction_category` valida input contra enum).

---

## Referência nos Specs

- CLAUDE.md: "Convenções de código / Convenções de nomenclatura"; "Exceção: enums ficam centralizados em `polaris/db/enums.py`. São pequenos, raramente mudam, e ter 1 arquivo por enum gera ruído sem ganhar nada"; "Stack — SQLAlchemy 2.x"; "Alembic — toda alteração de schema ganha migration alongside"
- prd.md: [§5.2.1 Taxonomia](../../prd.md#521-taxonomia) — fonte primária dos 11 valores e exemplos por categoria; [§5.2.2 Notas de design](../../prd.md#522-notas-de-design) — `flat`, `debt_and_interest ≠ parcelamentos`, `income`/`investments` carregam sinal, `other` deve ser raro
- schema.md: [`fixed_expense_template.category`](../../schema.md#fixed_expense_template), [`fixed_expense_entry.category`](../../schema.md#fixed_expense_entry), [`bank_transaction.category`](../../schema.md#bank_transaction) — todas tipo `string`; [`credit_card_purchase`](../../schema.md#credit_card_purchase) — gap de coluna `category`; "Templates e entries" invariantes — denormalização de `category` template→entry
- tools.md: [§6.1 grupo `expenses`](../../tools.md#61-grupo-expenses) — `correct_transaction_category` valida entrada contra a taxonomia; `get_spend_by_category` agrega por valor do enum
- use_cases.md: §4 ("Classificação de transação por LLM com structured output"; "Categoria ambígua → pergunta no chat")

---

## Arquivos Envolvidos

**Criar:**

- `polaris/classification/taxonomy.py`:
  - Re-exporta `TransactionCategory` (alias do enum em `polaris/db/enums.py`) — caller usa `from polaris.classification import TransactionCategory`
  - `def is_valid_category(value: str) -> bool` — true se `value` é um dos 11 valores (case-sensitive, lowercase)
  - `def coerce_category(value: str | None, *, default: TransactionCategory = TransactionCategory.other) -> TransactionCategory` — aceita `None`/string vazia → `default`; string válida → enum; string inválida → `ValueError("unknown category: {value!r} (valid: {sorted(enum)})")`
  - `def category_descriptions() -> dict[TransactionCategory, str]` — mapa `enum → descrição em inglês curta` para alimentar prompt do LLM (consumido por feature 29). Conteúdo derivado de [PRD §5.2.1](../../prd.md#521-taxonomia) tabela. Texto **em inglês** (prompt de LLM é interno; localizou-se a UX, não o LLM)
  - `TAXONOMY_VERSION: int = 1` — bump quando taxonomia mudar; consumido por cache (feature 30) para invalidação futura (placeholder; cache atual ignora; documentado para evolução)
- `polaris/classification/__init__.py`:
  - Re-exporta `TransactionCategory`, `is_valid_category`, `coerce_category`, `category_descriptions`, `TAXONOMY_VERSION`
- `migrations/versions/0003_credit_card_purchase_category.py`:
  - Usar `with op.batch_alter_table("credit_card_purchase") as batch:` e `batch.add_column(sa.Column("category", sa.String(), nullable=False, server_default="other"))`
  - `server_default="other"` cobre rows existentes durante o ALTER/recreate do SQLite; não precisa de `op.execute("UPDATE ...")` separado, mas o teste deve provar que rows antigas recebem `"other"`
  - `downgrade()`: `batch.drop_column("category")` via `batch_alter_table`
- `tests/unit/classification/__init__.py`
- `tests/unit/classification/test_taxonomy.py` — testes do enum + helpers
- `tests/integration/classification/__init__.py`
- `tests/integration/classification/test_taxonomy_migration.py` — verifica que coluna `category` existe em `credit_card_purchase` e default `"other"` foi aplicado

**Modificar:**

- `polaris/db/enums.py`:
  - Adicionar `class TransactionCategory(StrEnum)` com 11 valores: `housing | food | transport | health | education | leisure_and_personal | subscriptions | debt_and_interest | income | investments | other`. Ordem segue PRD §5.2.1 (canônico para iteração determinística no prompt do LLM da feature 29)
- `polaris/db/models/credit_card_purchase.py`:
  - Adicionar `category: Mapped[str] = mapped_column(String, nullable=False, server_default="other")` — alinhado com convenção de outras tabelas (`String`, não `SQLEnum`); `server_default` cobre inserts via SQL cru (CLAUDE.md "server_default em todos os campos com default")
- `polaris/cards/domain/credit_card_purchase.py` (nome real atual da slice):
  - Adicionar `category: str = "other"` ao dataclass `CreditCardPurchase`; atenção à regra de dataclasses: não colocar um campo com default antes de campos obrigatórios sem default. No modelo atual, ou posicionar `category` depois de `subscription_subcategory`, ou dar default `None` a `subscription_subcategory`
  - Validação no `__post_init__` via `coerce_category` para rejeitar valores fora da taxonomia em runtime
- `polaris/cards/mapper.py`:
  - Estender `PurchaseMapper`/`CreditCardPurchaseMapper` para incluir `category` no roundtrip ORM↔entidade
- `tests/integration/cards/` (existentes da feature 23):
  - Atualizar fixtures que constroem `CreditCardPurchase` para passar `category="other"` ou esperar default
  - Verificar que tests passam após adicionar a coluna

**Não modificar:**

- `polaris/db/models/{fixed_expense_template,fixed_expense_entry,bank_transaction}.py` — `category` já existe como `String`; nenhuma mudança de tipo
- `polaris/db/models/credit_card_invoice_line.py` — sem coluna `category` (decisão documentada acima)

---

## Critérios de Aceitação

**Enum `TransactionCategory`**

- [ ] Definido em `polaris/db/enums.py` como `StrEnum` (segue padrão dos outros enums da feature 03)
- [ ] Exatamente 11 membros, na ordem: `housing, food, transport, health, education, leisure_and_personal, subscriptions, debt_and_interest, income, investments, other`
- [ ] `TransactionCategory.housing.value == "housing"` (StrEnum garante)
- [ ] `list(TransactionCategory)` retorna os 11 na ordem declarada — testes asseguram contra reordenação acidental
- [ ] Re-exportado de `polaris.classification` para que clientes não dependam de `polaris.db.enums` diretamente

**Helpers de validação**

- [ ] `is_valid_category("housing")` → `True`
- [ ] `is_valid_category("HOUSING")` → `False` (case-sensitive)
- [ ] `is_valid_category("housing ")` → `False` (sem trim implícito)
- [ ] `is_valid_category("unknown")` → `False`
- [ ] `is_valid_category("")` → `False`
- [ ] `coerce_category("housing")` → `TransactionCategory.housing`
- [ ] `coerce_category(None)` → `TransactionCategory.other`
- [ ] `coerce_category("")` → `TransactionCategory.other`
- [ ] `coerce_category("HOUSING")` → `ValueError` com mensagem que inclua a string recebida e a lista de valores válidos
- [ ] `coerce_category("nonsense")` → `ValueError`
- [ ] `coerce_category(None, default=TransactionCategory.food)` → `TransactionCategory.food`
- [ ] `category_descriptions()` retorna `dict[TransactionCategory, str]` com 11 entradas; cada descrição não-vazia e em inglês; chaves são exatamente os 11 membros do enum
- [ ] `TAXONOMY_VERSION == 1`

**Schema `credit_card_purchase.category`**

- [ ] Coluna `category` adicionada via migration `0003_credit_card_purchase_category`
- [ ] Tipo `String`, `NOT NULL`, `server_default = "other"`
- [ ] Migration `upgrade()` cobre rows existentes via `server_default="other"`; Alembic não precisa ser reexecutável manualmente fora do controle de versão
- [ ] `downgrade()` remove a coluna sem perda das outras
- [ ] Migration usa `batch_alter_table` (necessário em SQLite)
- [ ] Drift check (`tests/integration/db/test_alembic_drift.py`) continua passando após upgrade — model em sincronia com migration

**Domain `CreditCardPurchase` (slice `cards/`)**

- [ ] Aggregate da slice `polaris/cards/` ganha `category: str` (default `"other"`) sem violar a ordenação de campos da dataclass
- [ ] `__post_init__` (ou factory) valida `category` via `coerce_category(self.category)` — strings fora da taxonomia levantam `ValueError`. Mantém domínio limpo de strings inválidas
- [ ] Mapper roundtrip: `to_model(entity).category == entity.category`; `to_entity(model).category == model.category`
- [ ] Re-upload de fatura existente (feature 23) **não sobrescreve** `category` se a `purchase` já existir e tiver categoria diferente de `"other"` — preservação da classificação prévia. Quando `existing.category != "other"`, mantém; quando `existing.category == "other"`, accept overwrite (provavelmente vai virar `"other"` mesmo, é noop). **Razão:** classifier (feature 29) substitui `"other"` por categoria real depois; re-uploads não devem desfazer

**Tests (unit)**

- [ ] `test_taxonomy_has_exactly_11_members`
- [ ] `test_taxonomy_member_order_matches_prd`
- [ ] `test_taxonomy_values_are_lowercase_snake`
- [ ] `test_is_valid_category_accepts_all_11`
- [ ] `test_is_valid_category_rejects_uppercase`
- [ ] `test_is_valid_category_rejects_unknown`
- [ ] `test_is_valid_category_rejects_empty_string`
- [ ] `test_coerce_category_returns_enum_for_valid`
- [ ] `test_coerce_category_returns_default_for_none`
- [ ] `test_coerce_category_returns_default_for_empty_string`
- [ ] `test_coerce_category_raises_for_invalid`
- [ ] `test_coerce_category_respects_custom_default`
- [ ] `test_category_descriptions_has_entry_for_every_member`
- [ ] `test_category_descriptions_in_english_non_empty`
- [ ] `test_taxonomy_version_is_one`
- [ ] `test_purchase_post_init_rejects_invalid_category` — domain
- [ ] `test_purchase_post_init_accepts_default_other` — sem categoria → `"other"`

**Tests (integration)**

- [ ] `test_credit_card_purchase_category_column_exists` — `inspect(engine).get_columns("credit_card_purchase")` contém `category` com `nullable=False`, `default == "other"`
- [ ] `test_credit_card_purchase_default_category_is_other` — insert de purchase sem `category` explícito → `category == "other"` no SELECT
- [ ] `test_credit_card_purchase_category_persists_roundtrip` — service salva purchase com `category="food"` → SELECT devolve `"food"`
- [ ] `test_credit_card_purchase_reupload_preserves_existing_category` — upsert com categoria pré-classificada não vira `"other"` ao re-rodar `apply_invoice_parse` (feature 23)
- [ ] `test_alembic_drift_after_0003` — `compare_metadata` retorna diff vazio
- [ ] `pytest tests/unit/classification tests/integration/classification tests/integration/cards` passa
- [ ] `pytest` (suíte completa) passa
- [ ] `ruff check polaris tests migrations` passa

**Convenções**

- [ ] `TransactionCategory` em `polaris/db/enums.py` (centralização de enums — exceção do CLAUDE.md "1 arquivo por entidade ... exceção: enums")
- [ ] Helpers em `polaris/classification/taxonomy.py` (slice classificação; orchestration/adapter, sem `domain/`)
- [ ] Code em inglês
- [ ] Sem `print`; só `loguru`
- [ ] Migration usa `batch_alter_table` (CLAUDE.md "render_as_batch=True")
- [ ] Sem `Base.metadata.create_all` na migration (CLAUDE.md "Nunca em migrations posteriores à 0001")

---

## Fora do Escopo

- **Classificador LLM** — feature [`29_transaction_classifier`](../29_transaction_classifier/spec.md). Esta feature 28 não classifica nada; só fornece o vocabulário.
- **Cache de classificação** — feature [`30_classification_cache`](../30_classification_cache/spec.md). Tabela `transaction_category_cache` já existe (feature 03); a integração com a taxonomia mora lá.
- **Few-shot** — feature [`31_few_shot_corrections`](../31_few_shot_corrections/spec.md). `category_descriptions()` já fica pronto para a feature 29 consumir; few-shot é injeção separada.
- **Subcategoria de assinatura** — feature [`32_subscription_subcategorizer`](../32_subscription_subcategorizer/spec.md). `SubscriptionSubcategory` enum já existe desde feature 03; aquela feature popula via classificador.
- **Migração de tipo de coluna `String` → `SQLEnum`** — fora; flexibilidade de `String` é deliberada (PRD §5.2.2 prevê evolução pra 2 níveis). Validação de taxonomia mora na fronteira via `coerce_category`.
- **`credit_card_invoice_line.category`** — fora; categoria mora em `credit_card_purchase` (a compra carrega a categoria; parcelas herdam). PRD §9.7 será re-interpretado pela feature 34 ao implementar `correct_transaction_category` com `source_type` discriminator.
- **Backfill da `category` de `credit_card_purchase` por LLM** — fora; backfill da migration usa `"other"` literal. Classificador (feature 29) populará valores reais quando rodar.
- **Aliases / sinônimos** ("housing" também aceita "moradia") — fora; LLM faz a tradução semântica em runtime, taxonomia é canônica em inglês.
- **Localização das descrições** (pt-BR/en-US) — fora; `category_descriptions()` é prompt interno de LLM (sempre inglês). Localização da UX é responsabilidade de feature 42 (`i18n_locale`).
- **Tabela `category` separada (vs. enum)** — descartada; PRD §5.2.1 lista 11 valores fixos, sem propriedades dinâmicas, e o overhead de tabela + FK não compensa. Se taxonomia evoluir pra 2 níveis ou ganhar metadados (orçamento por categoria, ícone), avaliamos migração futura.
