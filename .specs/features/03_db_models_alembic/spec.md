# Feature 03 — db_models_alembic

## Objetivo

Materializar **todas as 17 tabelas** definidas em [`schema.md`](../../schema.md) como ORM Models SQLAlchemy 2.x (`Mapped[T]` declarativo, **anêmicos** — sem métodos de regra de negócio, conforme [`CLAUDE.md`](../../../CLAUDE.md) — Camadas), expor uma engine + sessionmaker apontados para `${DATA_DIR}/polaris.sqlite`, versionar o schema completo na **migration 0001** do Alembic, e entregar o **`Mapper` genérico** que repositories DDD usarão para converter ORM ↔ entidade pura. A migration tem que rodar limpa contra um SQLite vazio e produzir um banco isomorfo aos modelos (validado por integration test).

Esta feature é a **espinha dorsal de persistência** — toda outra feature (LLM config, ingestão, classificação, debate, alertas, observabilidade) lê/escreve em tabelas definidas aqui via `<slice>/repository.py`. A fixture `integration_db` ([§7.6.3](../../prd.md#763-setup-de-integration-test--sqlite-efêmero)) também depende desta migration para funcionar.

**Convenções DDD desta feature** (ratificadas em [`CLAUDE.md`](../../../CLAUDE.md)):

- ORM Models moram em `polaris/db/models/`, **1 arquivo por tabela**, **classe com sufixo `Model`** (ex.: `CreditCardInvoiceModel`).
- Models são **anêmicos**: só `Mapped[...]` + `relationship`. Zero método de regra de negócio.
- Lógica de negócio mora em `<slice>/domain/<entity>.py` (dataclass pura) — **fora do escopo desta feature**; entidades nascem nas slices DDD que as requerem.
- `polaris/db/mapper.py` entrega o `Mapper[M, E]` genérico que valida alinhamento Model ↔ entity em import time e converte bidireccionalmente. Cada slice DDD subclassa para suas entidades.

---

## Referência nos Specs

- CLAUDE.md: "Camadas" (Models são anêmicos), "Convenções de nomenclatura" (sufixo `Model`), "Notas práticas DDD / Pydantic não é domínio" (DB cruza fronteira via Model dentro do repository), "SQLAlchemy 2.x declarativo" em Convenções de código
- prd.md: [§7.3 Modelo de dados](../../prd.md#73-modelo-de-dados), [§7.5.4 Persistência e migrations](../../prd.md#754-persistência-e-migrations), [§7.6.3 Setup de integration test — SQLite efêmero](../../prd.md#763-setup-de-integration-test--sqlite-efêmero)
- schema.md: **todas** as 17 tabelas e suas constraints — fonte de verdade desta feature
- tools.md: — (modelos suportam tudo, mas tools são em features posteriores)
- use_cases.md: §11 (robustez)

---

## Arquivos Envolvidos

**Criar:**

- `polaris/db/__init__.py` — re-exporta `Base`, `get_engine`, `get_session`, `Mapper`, `MappingError`
- `polaris/db/base.py` — `class Base(DeclarativeBase)` + naming convention de constraints (importante pra Alembic gerar nomes determinísticos)
- `polaris/db/engine.py` — `get_engine()` lazy, session factory lazy interno, helper `get_session()` (context manager)
- `polaris/db/mapper.py` — `Mapper[M, E]` genérico para conversão ORM ↔ entidade DDD, validação alinhamento em import time
- `polaris/db/models/__init__.py` — re-exporta cada Model (sufixo `Model`)
- `polaris/db/models/fixed_expense_template.py` — class `FixedExpenseTemplateModel`
- `polaris/db/models/fixed_expense_entry.py` — class `FixedExpenseEntryModel`
- `polaris/db/models/long_term_commitment.py` — class `LongTermCommitmentModel`
- `polaris/db/models/ingestion_log.py` — class `IngestionLogModel`
- `polaris/db/models/credit_card.py` — class `CreditCardModel`
- `polaris/db/models/credit_card_invoice.py` — class `CreditCardInvoiceModel`
- `polaris/db/models/credit_card_purchase.py` — class `CreditCardPurchaseModel`
- `polaris/db/models/credit_card_invoice_line.py` — class `CreditCardInvoiceLineModel`
- `polaris/db/models/conversation_session.py` — class `ConversationSessionModel`
- `polaris/db/models/debate_session.py` — class `DebateSessionModel`
- `polaris/db/models/bank_transaction.py` — class `BankTransactionModel`
- `polaris/db/models/alert_config.py` — class `AlertConfigModel`
- `polaris/db/models/alert_history.py` — class `AlertHistoryModel`
- `polaris/db/models/transaction_category_cache.py` — class `TransactionCategoryCacheModel`
- `polaris/db/models/market_rate.py` — class `MarketRateModel`
- `polaris/db/models/llm_config.py` — class `LLMConfigModel`
- `polaris/db/models/llm_usage.py` — class `LLMUsageModel`
- `polaris/db/enums.py` — enums Python centralizados, **sem sufixo `Model`** porque não são tabelas (`CreditCardBrand`, `InvoiceStatus`, `ExpenseKind`, `SubscriptionSubcategory`, `LongTermCategory`, `IngestionStatus`, `ConversationState`, `DebateStatus`, `LLMProvider`, `CategoryCacheSource`)
- `alembic.ini` — config base do Alembic (path `migrations/`, sqlalchemy.url placeholder substituído em runtime)
- `migrations/env.py` — script `env.py` do Alembic; lê `DATA_DIR` via `Settings`, importa `Base.metadata`, suporta `offline` e `online`, usa `render_as_batch=True` (para SQLite)
- `migrations/script.py.mako` — template padrão do Alembic
- `migrations/versions/0001_initial_schema.py` — migration inicial que usa `Base.metadata.create_all()`/`drop_all()` para criar/remover o snapshot completo das 17 tabelas; migrations futuras usam operações Alembic explícitas
- `tests/integration/__init__.py` (se ausente)
- `tests/integration/conftest.py` — fixture `integration_db` (escopo session) conforme [§7.6.3](../../prd.md#763-setup-de-integration-test--sqlite-efêmero)
- `tests/integration/db/__init__.py`
- `tests/integration/db/test_migration_initial.py`
- `tests/integration/db/test_alembic_drift.py` — verifica `compare_metadata` zero-diff entre `Base.metadata` e migration head
- `tests/unit/db/__init__.py`
- `tests/unit/db/test_mapper.py` — unit tests do `Mapper` genérico

**Modificar:**

- `polaris/config/settings.py` — adicionar property derivada `database_url: str` que retorna `f"sqlite:///{self.data_dir}/polaris.sqlite"`

---

## Critérios de Aceitação

**ORM Models SQLAlchemy 2.x — anêmicos**

- [ ] Existe `polaris.db.base.Base = DeclarativeBase` configurado com naming convention que cobre `ix`, `uq`, `ck`, `fk`, `pk` (necessário pro Alembic gerar nomes estáveis em SQLite)
- [ ] Todos os 17 modelos usam estilo declarativo 2.x (`Mapped[T]` + `mapped_column(...)`); nenhum modelo usa `Column(...)` legado
- [ ] **Toda classe ORM usa sufixo `Model`** (ex.: `FixedExpenseTemplateModel`, `CreditCardInvoiceModel`, `LLMConfigModel`) — convenção ratificada em [`CLAUDE.md`](../../../CLAUDE.md) — Convenções de nomenclatura
- [ ] **Models são anêmicos**: só `Mapped[...]` e `relationship`. **Zero método** de regra de negócio, zero `@property` de cálculo, zero `__post_init__` de validação. Lógica de domínio mora em `<slice>/domain/<entity>.py` em features futuras
- [ ] Cada modelo cobre **exatamente** os campos listados em [`schema.md`](../../schema.md) — nem a mais, nem a menos. Tipos: `uuid` → `String(36)` com default `lambda: str(uuid4())`; `decimal` → `Numeric(precision=14, scale=2)`; `timestamp` → `DateTime(timezone=True)`; `date` → `Date`; `char(N)` → `String(N)`; `JSON` → `JSON` do SQLAlchemy; enums → `SQLEnum(EnumPython, name="<snake>")`
- [ ] Todos os campos obrigatórios em `schema.md` são `nullable=False`; campos marcados `nullable` no schema são `nullable=True`
- [ ] Defaults conforme schema: `credit_card_invoice.status` default `"draft"`; `alert_config.enabled` default `True`; `transaction_category_cache.hit_count` default `0`
- [ ] FKs cobertas:
  - `fixed_expense_template.commitment_id` → `long_term_commitment.id` (nullable)
  - `fixed_expense_template.ingestion_id` → `ingestion_log.id` (nullable)
  - `fixed_expense_entry.template_id` → `fixed_expense_template.id` (nullable)
  - `credit_card_invoice.card_id` → `credit_card.id` (not null)
  - `credit_card_invoice.ingestion_id` → `ingestion_log.id`
  - `credit_card_purchase.card_id` → `credit_card.id` (not null)
  - `credit_card_invoice_line.invoice_id` → `credit_card_invoice.id`
  - `credit_card_invoice_line.purchase_id` → `credit_card_purchase.id`
  - `bank_transaction.entry_id` → `fixed_expense_entry.id` (nullable)
  - `bank_transaction.ingestion_id` → `ingestion_log.id`
- [ ] PK de `conversation_session` é `telegram_user_id` (BigInteger), não uma coluna `id`
- [ ] PK de `transaction_category_cache` é `description_normalized` (String), não uma coluna `id`
- [ ] PK de `alert_config` é `alert_id` (String), não uma coluna `id`
- [ ] PK de `market_rate` é `key` (String), não uma coluna `id`
- [ ] `llm_config.id` tem `CheckConstraint("id = 1")` — garantia de singleton
- [ ] Enums Python em `polaris/db/enums.py` cobrem **exatamente** os valores listados em `schema.md`:
  - `CreditCardBrand`: `visa`, `mastercard`, `amex`, `elo`, `other`
  - `InvoiceStatus`: `draft`, `closed`
  - `ExpenseKind`: `recurring`, `long_term`
  - `SubscriptionSubcategory`: `streaming`, `gym`, `saas`, `news`, `app_subscription`, `other`
  - `LongTermCategory`: `financing`, `education`, `installment`, `other`
  - `IngestionStatus`: `ok`, `partial`, `failed`
  - `ConversationState`: `idle`, `awaiting_debate_answer`, `awaiting_confirmation`, `awaiting_file_classification`
  - `DebateStatus`: `running`, `paused_awaiting_user`, `completed`, `abandoned`
  - `LLMProvider`: `openai`, `anthropic`, `gemini`
  - `CategoryCacheSource`: `llm`, `user_correction`

**Constraints únicas (todas em [`schema.md` § Chaves únicas](../../schema.md#chaves-únicas-constraints))**

- [ ] `fixed_expense_template`: índice único em `lower(description)` — em SQLite via `Index("uq_fixed_expense_template_description_lower", func.lower(column("description")), unique=True)`
- [ ] `fixed_expense_entry`: índice único parcial em `(template_id, reference_month)` WHERE `template_id IS NOT NULL`
- [ ] `long_term_commitment`: índice único em `lower(description)`
- [ ] `credit_card`: `UniqueConstraint(nickname)` + índice único parcial em `last_four_digits` WHERE `last_four_digits IS NOT NULL`
- [ ] `credit_card_invoice`: `UniqueConstraint(card_id, reference_month)`
- [ ] `credit_card_purchase`: índice único em `(card_id, lower(description), installments_total, first_installment_month)`
- [ ] `credit_card_invoice_line`: `UniqueConstraint(invoice_id, purchase_id, installment_number)`
- [ ] `debate_session`: índice único parcial em `telegram_user_id` WHERE `status = 'paused_awaiting_user'`
- [ ] `bank_transaction`: índice único parcial em `external_id` WHERE `external_id IS NOT NULL`
- [ ] `alert_history`: `UniqueConstraint(alert_id, dedup_key)`

**Engine e session**

- [ ] `polaris.db.engine.get_engine()` é função lazy que constrói com URL `Settings().database_url` — apontando para `${DATA_DIR}/polaris.sqlite`. **Nunca** `engine = create_engine(...)` no top-level (quebra `polaris --version` em ambiente sem envs)
- [ ] Engine configura `connect_args={"check_same_thread": False}` (necessário para SQLite + APScheduler que será introduzido em features futuras)
- [ ] Session factory é lazy e interno ao módulo (ex.: `_get_session_factory()` cacheado); importar `polaris.db` não chama `get_engine()` nem valida `Settings()`
- [ ] `polaris.db.get_session()` é context manager (`@contextmanager`) que retorna sessão e fecha no fim mesmo em exceção
- [ ] `polaris/db/__init__.py` re-exporta `Base`, `get_engine`, `get_session`, `Mapper`, `MappingError`

**Mapper genérico (`polaris/db/mapper.py`)**

Helper que repositories DDD vão usar pra converter `Model` ↔ entidade pura ([`CLAUDE.md`](../../../CLAUDE.md) — Camadas / Repository).

- [ ] Existe `polaris.db.mapper.Mapper[M, E]` — classe base genérica com `M` bound em `Base` e `E` é o tipo da entidade (dataclass)
- [ ] Subclasse concreta declara `model: type[Base]` (Model SQLAlchemy concreto), `entity: type` (dataclass), opcionais `relationships: dict[str, type[Mapper]]` e `ignore_columns: frozenset[str]`
- [ ] `__init_subclass__` valida alinhamento **em import time** (não em runtime); divergência levanta `MappingError` antes de qualquer query rodar
- [ ] Validações cobertas em import time (cada uma é caso de teste):
  - Entidade precisa ser `@dataclass` — caso contrário `MappingError`
  - Model precisa ser SQLAlchemy mapper válido — caso contrário `MappingError`
  - **Cobertura bidirecional**: toda field da entidade tem que mapear pra coluna do Model OU relationship; toda coluna do Model (exceto `ignore_columns`) tem que existir como field na entidade. Mismatch dos dois lados → `MappingError` listando os campos
  - **Type compatibility**: tipo da field na entidade tem que ser compatível com `column.type.python_type` (igual, subclasse ou tirado de `Optional[T]`)
  - **Relationships explícitas**: relationship usada na entidade precisa ter Mapper aninhado declarado em `relationships`; declaração de relationship inexistente no Model → `MappingError`; valor de `relationships` que não é subclasse de `Mapper` → `MappingError`
  - `ignore_columns` listando coluna inexistente → `MappingError`
- [ ] `Mapper.to_entity(row: M) -> E` converte ORM → entidade; rejeita instâncias de tipo errado com `MappingError`; ignora `ignore_columns`; recursivamente converte relationships declaradas
- [ ] `Mapper.to_model(entity: E, row: M | None = None) -> M` converte entidade → ORM. **Semântica:** quando `row=None` (criando), copia colunas + relationships (constrói filhos via Mapper aninhado). Quando `row` fornecido (atualizando), copia **só colunas** — relationships ficam intactas, preservando PK e `ignore_columns`. Razão: replace cego de relationships causa delete+insert dos mesmos filhos sob `cascade="all, delete-orphan"`, arriscado e desnecessário; sync de filhos é responsabilidade explícita do repository quando aplicável.
- [ ] Subclasse abstrata (sem `model`/`entity` set) tem `_abstract = True` e levanta `MappingError` ao tentar `to_entity`/`to_model`
- [ ] Helper **não** vaza Models: chamadores nunca recebem `Model` de `to_entity`, nunca passam Model em `to_model`

**Unit tests do Mapper (`tests/unit/db/test_mapper.py`)** — sem DB, sem LLM:

- [ ] Define Models e dataclass entities **inline** num `_TestBase(DeclarativeBase)` privado, evitando colisão com `polaris.db.base.Base`
- [ ] `test_aligned_mapper_loads_without_error` — happy path
- [ ] `test_entity_must_be_dataclass` — class de entidade não-dataclass → `MappingError`
- [ ] `test_model_must_be_sqlalchemy_mapper` — Model que não é mapper SQLAlchemy → `MappingError`
- [ ] `test_entity_field_with_no_orm_counterpart_raises` — field órfã na entidade → erro com nome da field
- [ ] `test_model_column_missing_from_entity_raises` — coluna sem field correspondente → erro
- [ ] `test_ignore_columns_with_unknown_name_raises` — `ignore_columns` lista coluna inexistente → erro
- [ ] `test_type_mismatch_raises` — `int` na entidade vs `String` no Model → erro com tipos formatados
- [ ] `test_optional_types_are_compatible` — `int | None` na entidade vs `Mapped[int]` passa
- [ ] `test_undeclared_relationship_in_entity_raises` — entidade tem `list[Child]` sem Mapper aninhado em `relationships` → erro
- [ ] `test_declared_relationship_not_on_model_raises` — `relationships` referencia rel inexistente → erro
- [ ] `test_relationship_value_must_be_mapper_subclass` — valor que não é subclasse de `Mapper` → erro
- [ ] `test_to_entity_copies_columns_and_skips_ignored`
- [ ] `test_to_entity_walks_list_relationship` — relationship one-to-many converte cada filho
- [ ] `test_to_entity_rejects_wrong_row_type`
- [ ] `test_to_model_creates_new_row`
- [ ] `test_to_model_updates_existing_row_in_place` — verifica que `ignore_columns` ficam intocadas
- [ ] `test_to_model_rejects_wrong_entity_type` e `test_to_model_rejects_wrong_row_type`
- [ ] `test_to_model_handles_list_relationship` e `test_to_model_handles_empty_list_relationship` (criando — `row=None`)
- [ ] `test_to_model_update_preserves_existing_relationships` — atualizando (`row` fornecido), relationships já carregadas no row ficam intactas, mesmo quando a entity tem outros filhos
- [ ] `test_abstract_mapper_cannot_convert` — subclasse sem `model`/`entity` levanta `MappingError` em `to_entity`/`to_model`
- [ ] `pytest tests/unit/db` passa sem warning de SQLAlchemy

**Alembic**

- [ ] `alembic.ini` aponta `script_location = migrations`; `sqlalchemy.url` é placeholder vazio (substituído em runtime)
- [ ] `migrations/env.py` lê `Settings().database_url` quando `config.get_main_option("sqlalchemy.url")` está vazio
- [ ] `migrations/env.py` importa `polaris.db.base.Base` e `polaris.db.models` (efeito colateral de registrar todos os modelos no `metadata`)
- [ ] `migrations/env.py` chama `context.configure(..., render_as_batch=True)` em ambos os modos online/offline (suporte a `ALTER TABLE` em SQLite)
- [ ] `migrations/versions/0001_initial_schema.py` tem `revision = "0001"`, `down_revision = None`; `upgrade()` importa todos os Models e chama `Base.metadata.create_all(bind=op.get_bind())`
- [ ] `downgrade()` chama `Base.metadata.drop_all(bind=op.get_bind())`. **Exceção permitida só na migration 0001:** migrations futuras usam `op.create_table`, `op.add_column`, `batch_alter_table`, etc.; nunca `metadata.create_all`
- [ ] `alembic upgrade head` contra um SQLite vazio cria o banco sem erro e termina na revisão `0001`
- [ ] `alembic check` (ou equivalente) confirma que `Base.metadata` está em sincronia com a migration — sem drift entre modelos e DDL

**Integration test**

- [ ] Fixture `integration_db` em `tests/integration/conftest.py` segue o padrão de [§7.6.3](../../prd.md#763-setup-de-integration-test--sqlite-efêmero): cria SQLite efêmero via `tempfile.NamedTemporaryFile`, roda `alembic upgrade head` contra ele, devolve a URL ao teste, deleta o arquivo no teardown
- [ ] `tests/integration/db/test_migration_initial.py` cobre:
  - **`test_all_tables_exist`** — após `upgrade head`, `inspector.get_table_names()` retorna **exatamente** as 17 tabelas esperadas (set comparison, sem extras nem faltantes; ignorar `alembic_version`)
  - **`test_unique_constraints_present`** — para cada tabela com unique constraint do schema.md, conferir que o índice/constraint foi criado (via `inspector.get_unique_constraints` e `inspector.get_indexes`)
  - **`test_partial_unique_index_debate_session_paused`** — inserir 2 debates `paused_awaiting_user` com mesmo `telegram_user_id` deve falhar com `IntegrityError`; inserir 2 com status diferente deve funcionar
  - **`test_partial_unique_external_id`** — `bank_transaction` com `external_id=NULL` aceita múltiplas linhas; mesmo `external_id` não-nulo duas vezes falha
  - **`test_llm_config_singleton_check`** — inserir `llm_config(id=2, ...)` falha com `IntegrityError` (check constraint)
  - **`test_downgrade_removes_all`** — após `alembic downgrade base`, `inspector.get_table_names()` volta a estar vazio (apenas `alembic_version` persiste)
- [ ] **`tests/integration/db/test_alembic_drift.py::test_no_drift_between_models_and_migration_head`** — usa `alembic.autogenerate.compare_metadata` contra `Base.metadata` em DB upgradeado; diff esperado é vazio (após filtrar índices baseados em expressão que SQLite não consegue refletir; documentar a limitação em `.specs/notes.md`)
- [ ] `pytest tests/integration/db` passa
- [ ] Testes de schema usam DB SQLite real (efêmero) — não mock; alinha com [§7.6.3](../../prd.md#763-setup-de-integration-test--sqlite-efêmero)

---

## Fora do Escopo

- Helper de upsert (`insert().on_conflict_do_update()`) — feature [`04_upsert_helper`](../04_upsert_helper/spec.md) cobre. Os Models desta feature suportam o uso, mas o helper em si é separado.
- **Entidades de domínio puras** (dataclass em `<slice>/domain/`) e **subclasses concretas de `Mapper`** (em `<slice>/mapper.py`) — nascem sob demanda nas features das slices DDD que as requerem. Esta feature entrega só o helper genérico, não as concretas.
- **Repositories** (`<slice>/repository.py`) — cada slice DDD entrega o seu. Esta feature entrega a infraestrutura (engine, session, mapper) que repositories consomem.
- Auto-migrate no startup do container e backup pré-migrate — feature [`06_startup_migration_backup`](../06_startup_migration_backup/spec.md).
- Bootstrap de dados iniciais (`alert_config`, `market_rate`, `llm_config` padrão) — features [`46_alert_config_bootstrap`](../../state.md), [`66_market_rate_table_tools`](../../state.md), [`09_llm_config_persistence`](../../state.md). Esta feature cria as tabelas vazias.
- CLI `polaris db migrate/rollback/backup/restore` — feature [`69_cli_db`](../../state.md) (consome a infra Alembic deste spec).
- Modelagem da nova tabela `bank_transaction` foi puxada para esta feature (era gap em `schema.md` segundo `tasks.md`); confirmar que a definição em `schema.md` está completa antes de modelar — se houver dúvida sobre algum campo, registrar em `.specs/notes.md`.
- Migrations subsequentes (alterações de schema) — cada feature posterior que altere schema entrega sua própria migration `XXXX_<slug>.py`.
