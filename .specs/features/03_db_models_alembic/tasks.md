# Tasks — Feature 03: db_models_alembic

## Antes de Começar

Leia antes de escrever qualquer linha:

- `.specs/features/03_db_models_alembic/spec.md`
- `CLAUDE.md` — "Camadas" (Models anêmicos), "Convenções de nomenclatura" (sufixo `Model`, `Mapper`), "SQLAlchemy 2.x declarativo" + "Alembic" em Convenções de código, "Notas práticas DDD / Pydantic não é domínio" (DB cruza fronteira via Model só dentro de repository)
- `.specs/schema.md` **inteira** — fonte de verdade dos 17 modelos, tipos, defaults e constraints
- `.specs/prd.md` [§7.3 Modelo de dados](../../prd.md#73-modelo-de-dados)
- `.specs/prd.md` [§7.5.4 Persistência e migrations](../../prd.md#754-persistência-e-migrations) — define `render_as_batch=True` e layout do volume
- `.specs/prd.md` [§7.6.3 Setup de integration test — SQLite efêmero](../../prd.md#763-setup-de-integration-test--sqlite-efêmero) — fixture canônica para integration tests
- `polaris/config/settings.py` (feature 01) — entender como `Settings.data_dir` é exposto antes de adicionar `database_url`
- `.specs/state.md` — confirma deps: `00`, `01` (precisa de `Settings.database_url`)

---

## Plano de Execução

TDD aplica — modelos têm constraints e a migration tem comportamento testável; o `Mapper` genérico tem validação determinística. Cinco grupos:

- **Grupo 1 — testes** (sequencial, pausa para aprovação): escreve `tests/integration/db/test_migration_initial.py`, `tests/integration/db/test_alembic_drift.py`, `tests/unit/db/test_mapper.py` e a fixture `integration_db`. **Pausa após criar testes.**
- **Grupo 2 — base + enums + engine** (após aprovação): infra de modelo declarativo, enums centralizados, engine/sessionmaker lazy. Pré-requisito dos demais.
- **Grupo 3a, 3b, 3c — Models** (paralelos entre si, depois do Grupo 2): 3 agentes dividem os 17 Models (sufixo `Model`) por área; cada agente conhece só os Models da sua fatia.
- **Grupo 4 — Alembic + migration 0001** (sequencial, depois dos 3 grupos de Models): `env.py`, `script.py.mako`, `0001_initial_schema.py`, validação `pytest`.
- **Grupo 5 — Mapper genérico** (paralelo ao Grupo 4 — não depende dos Models concretos, só do `Base`): implementa `polaris/db/mapper.py` até `tests/unit/db/test_mapper.py` passar.

A divisão dos Models em 3 grupos paralelos reduz o tempo de implementação sem criar conflitos (cada Model está em arquivo separado e os FKs entre tabelas são resolvidos por `String` no `ForeignKey(...)` — não exigem importação cruzada).

---

### Grupo 1 — Testes (um agente)

**Tarefa:** escrever a fixture `integration_db` e os testes (migration, drift, mapper) descritos no spec. Não escrever Models, Mapper, nem migration ainda.

1. Criar `tests/integration/__init__.py` (se ausente), `tests/integration/db/__init__.py` e `tests/unit/db/__init__.py`.

2. Criar `tests/integration/conftest.py`:
   - Fixture `integration_db` escopo `session` que:
     - Cria `tempfile.NamedTemporaryFile(suffix=".sqlite", delete=False)`, fecha imediatamente para liberar o handle.
     - Monta URL `sqlite:///{path}`.
     - Carrega `Config("alembic.ini")`, sobrescreve `sqlalchemy.url` com a URL do tempfile.
     - Roda `command.upgrade(cfg, "head")`.
     - `yield` retorna a URL.
     - No teardown, `os.unlink(tmp.name)`.
   - Fixture `integration_db_engine` escopo `function` que constrói um `create_engine(integration_db, future=True)` em cima da URL e descarta no fim.
   - Fixture `integration_db_session` escopo `function`: abre conexão, inicia transação aninhada (SAVEPOINT), entrega `Session(bind=conn)`, faz rollback no teardown — isolamento por teste.

3. Criar `tests/integration/db/test_migration_initial.py` com os 6 casos do spec:
   - `test_all_tables_exist`
   - `test_unique_constraints_present`
   - `test_partial_unique_index_debate_session_paused` (esperar `IntegrityError` da `sqlalchemy.exc`)
   - `test_partial_unique_external_id`
   - `test_llm_config_singleton_check`
   - `test_downgrade_removes_all` (usa `command.downgrade(cfg, "base")` em fixture isolada — não a `integration_db` session-scoped)
   - Conjunto exato de tabelas esperadas: as 17 do schema.md (`fixed_expense_template`, `fixed_expense_entry`, `long_term_commitment`, `ingestion_log`, `credit_card`, `credit_card_invoice`, `credit_card_purchase`, `credit_card_invoice_line`, `conversation_session`, `debate_session`, `bank_transaction`, `alert_config`, `alert_history`, `transaction_category_cache`, `market_rate`, `llm_config`, `llm_usage`). **Checagem obrigatória ao executar:** revisar `schema.md` e usar a contagem real lá.

4. Criar `tests/integration/db/test_alembic_drift.py`:
   - `test_no_drift_between_models_and_migration_head` — usa `MigrationContext.configure(connection)` + `compare_metadata(ctx, Base.metadata)`; após filtrar índices baseados em expressão (que SQLite não reflete), o diff deve ser vazio.

5. Criar `tests/unit/db/test_mapper.py` cobrindo todos os casos listados em "Unit tests do Mapper" no `spec.md`:
   - Definir `_TestBase(DeclarativeBase)` privado e Models/dataclasses inline para evitar colisão com `polaris.db.base.Base`.
   - Cobrir validação de import time (entity dataclass, model SA, cobertura bidirecional, ignore_columns inválido, type mismatch, optional, relationships declaradas/undeclared, valor-deve-ser-Mapper).
   - Cobrir conversão `to_entity` (copia colunas, skip ignored, walks list rel, rejeita row errado) e `to_model` (cria novo, atualiza in-place preservando ignored, rejeita tipos errados, list rel inclusive vazia).
   - Cobrir `abstract mapper` levantando `MappingError`.

6. Convenções:
   - `pytest`. Para asserts de integridade, importar `IntegrityError` de `sqlalchemy.exc`.
   - Inserts de teste podem usar `connection.execute(text("INSERT ..."))` — não exigir os Models ORM (Models podem nem existir ainda neste momento).
   - Testes do Mapper são **unit** (sem DB, sem LLM); só usam SQLAlchemy declarativo em memória.
   - Sem mocks em integration tests.

7. **Parar após criar testes.** Aguardar aprovação do usuário antes de prosseguir aos Grupos 2-5.

---

### Grupo 2 — Base + enums + engine (um agente, após aprovação)

**Tarefa:** criar `Base`, `enums.py`, `engine.py`, modificar `Settings` com `database_url`. Bloqueia os Grupos 3a/3b/3c e Grupo 5.

1. Adicionar em `polaris/config/settings.py`:
   ```python
   @property
   def database_url(self) -> str:
       return f"sqlite:///{self.data_dir}/polaris.sqlite"
   ```
   (computed property — não declarar como campo do BaseSettings).

2. Criar `polaris/db/base.py`:
   - `from sqlalchemy import MetaData`
   - `from sqlalchemy.orm import DeclarativeBase`
   - Definir `naming_convention` dict com `ix`, `uq`, `ck`, `fk`, `pk` (formato canônico Alembic).
   - `class Base(DeclarativeBase): metadata = MetaData(naming_convention=naming_convention)`.

3. Criar `polaris/db/enums.py` com **todos** os enums Python listados no spec — usar `enum.StrEnum` (Python 3.11+) para que valores sejam strings nativas, simplificando uso com SQLAlchemy `SQLEnum`. Enums **não** carregam sufixo `Model` (não são tabelas).

4. Criar `polaris/db/engine.py` com construção **lazy** (sem top-level `create_engine`):
   - `def get_engine() -> Engine: ...` cacheada (`functools.lru_cache(1)`) que constrói a engine na primeira chamada. Razão: importar `polaris.db` em ambiente sem envs (ex.: `polaris --version`) não pode forçar `Settings()` a validar.
   - Session factory lazy interno (ex.: `_get_session_factory()` cacheado) que cria `sessionmaker(bind=get_engine(), autoflush=False, expire_on_commit=False, class_=Session)` só na primeira chamada de `get_session()`.
   - `@contextmanager def get_session() -> Iterator[Session]: ...` com `try/yield/finally/close` — sem auto-commit; cabe ao chamador commitar ou fazer rollback (regra UoW de [`CLAUDE.md`](../../../CLAUDE.md): entrypoint controla transação).

5. `polaris/db/__init__.py`: re-exporta `Base`, `get_engine`, `get_session`. (Mapper é re-exportado depois pelo Grupo 5.)

6. `polaris/db/models/__init__.py`: vazio neste grupo (próximos grupos preenchem).

**Convenções:**

- SQLAlchemy 2.x exclusivamente (`Mapped[T]`, `mapped_column`, `DeclarativeBase`).
- Sem nullables implícitos; cada `mapped_column` declara `nullable=` quando relevante (default é `True` para `Optional[T]`, `False` para `T` — confiar no tipo Python só com Pydantic; aqui declarar explicitamente reduz ambiguidade).

---

### Grupo 3a — Models: gastos fixos + ingestão (um agente, paralelo a 3b/3c)

**Tarefa:** criar 4 Models: `FixedExpenseTemplateModel`, `FixedExpenseEntryModel`, `LongTermCommitmentModel`, `IngestionLogModel`. Cada um em arquivo próprio em `polaris/db/models/` (snake_case do nome da tabela).

1. Para cada arquivo: declarar classe `<TableName>Model(Base)` (ex.: `class FixedExpenseTemplateModel(Base)`) com `__tablename__` em snake_case (snake do nome SEM o sufixo `Model`). Importar enums necessários de `polaris.db.enums`.

2. **Models são anêmicos**: só `Mapped[...]` + `relationship`. Nenhum método, nenhuma `@property` de cálculo, nenhum `__post_init__`. Lógica de negócio nasce em `<slice>/domain/` em features futuras.

3. Cada Model cobre **exatamente** os campos de `schema.md` na ordem em que aparecem na tabela; tipos seguindo a convenção do spec (UUID via `String(36)` com `default=lambda: str(uuid4())`, `Decimal` via `Numeric(14, 2)`, etc.).

4. FKs: `mapped_column(String(36), ForeignKey("ingestion_log.id"), nullable=True)` etc. — usar referência por nome de **tabela** (string), não importar a classe alvo (evita ciclos).

5. Constraints e índices em `__table_args__`:
   - `FixedExpenseTemplateModel`: `Index("uq_fixed_expense_template_description_lower", func.lower(text("description")), unique=True)`.
   - `FixedExpenseEntryModel`: `Index("uq_fixed_expense_entry_template_month", "template_id", "reference_month", unique=True, sqlite_where=text("template_id IS NOT NULL"))`.
   - `LongTermCommitmentModel`: índice único em `lower(description)`.
   - `IngestionLogModel`: nenhuma constraint além da PK.

6. Atualizar `polaris/db/models/__init__.py` para `from .fixed_expense_template import FixedExpenseTemplateModel` etc., e expor todos via `__all__` (com sufixo `Model`).

---

### Grupo 3b — Models: cartões + transações bancárias (um agente, paralelo a 3a/3c)

**Tarefa:** criar 5 Models: `CreditCardModel`, `CreditCardInvoiceModel`, `CreditCardPurchaseModel`, `CreditCardInvoiceLineModel`, `BankTransactionModel`.

1. Mesmo padrão do 3a (anêmicos, sufixo `Model`, snake do tablename sem `Model`).

2. Constraints:
   - `CreditCardModel`: `UniqueConstraint("nickname")` + `Index("uq_credit_card_last_four", "last_four_digits", unique=True, sqlite_where=text("last_four_digits IS NOT NULL"))`.
   - `CreditCardInvoiceModel`: `UniqueConstraint("card_id", "reference_month")`.
   - `CreditCardPurchaseModel`: `Index("uq_credit_card_purchase_match", "card_id", func.lower(text("description")), "installments_total", "first_installment_month", unique=True)`.
   - `CreditCardInvoiceLineModel`: `UniqueConstraint("invoice_id", "purchase_id", "installment_number")`.
   - `BankTransactionModel`: `Index("uq_bank_transaction_external_id", "external_id", unique=True, sqlite_where=text("external_id IS NOT NULL"))`.

3. **Atenção a `BankTransactionModel`**: `value` carrega sinal (positivo = entrada, negativo = saída) — modelar como `Numeric(14, 2)` regular; sem CheckConstraint de sinal.

4. Atualizar `polaris/db/models/__init__.py` para incluir os 5 Models.

---

### Grupo 3c — Models: conversa, debate, alertas, classificação, mercado, LLM (um agente, paralelo a 3a/3b)

**Tarefa:** criar os 8 Models restantes: `ConversationSessionModel`, `DebateSessionModel`, `AlertConfigModel`, `AlertHistoryModel`, `TransactionCategoryCacheModel`, `MarketRateModel`, `LLMConfigModel`, `LLMUsageModel`.

1. Mesmo padrão (anêmicos, sufixo `Model`).

2. Atenção especial:
   - `ConversationSessionModel.telegram_user_id`: PK, `BigInteger`, `primary_key=True`. Sem coluna `id`.
   - `TransactionCategoryCacheModel.description_normalized`: PK `String`. Sem coluna `id`.
   - `AlertConfigModel.alert_id`: PK `String`. Sem coluna `id`.
   - `MarketRateModel.key`: PK `String`. Sem coluna `id`.
   - `LLMConfigModel`: `id: Mapped[int] = mapped_column(Integer, primary_key=True)` + `__table_args__ = (CheckConstraint("id = 1", name="ck_llm_config_singleton"),)`.
   - `DebateSessionModel`: `__table_args__ = (Index("uq_debate_session_paused_user", "telegram_user_id", unique=True, sqlite_where=text("status = 'paused_awaiting_user'")),)`.
   - `AlertHistoryModel`: `UniqueConstraint("alert_id", "dedup_key")`.
   - `LLMUsageModel`: nenhuma constraint além da PK; `error` é `String`, nullable.

3. Atualizar `polaris/db/models/__init__.py` para incluir os 8 Models.

---

### Grupo 4 — Alembic + migration 0001 (um agente, sequencial após 3a/3b/3c)

**Tarefa:** wire-up Alembic e gerar a migration inicial; rodar os testes do Grupo 1.

1. Criar `alembic.ini` na raiz com:
   ```ini
   [alembic]
   script_location = migrations
   sqlalchemy.url =
   ```
   (URL vazia — `env.py` resolve em runtime).

2. Criar `migrations/env.py`:
   - Carrega `Settings()` no início (precisa do `python-dotenv` da feature 01).
   - Importa `polaris.db.base.Base` e `polaris.db.models` (efeito colateral do `__init__` registra todos os modelos).
   - Resolve URL: usa `config.get_main_option("sqlalchemy.url")` se não-vazio (testes injetam), senão `Settings().database_url`.
   - `target_metadata = Base.metadata`.
   - Implementa `run_migrations_offline()` e `run_migrations_online()` com `render_as_batch=True` e `compare_type=True`.

3. Criar `migrations/script.py.mako` (template padrão do Alembic — copiar do `alembic init` skeleton).

4. Criar `migrations/versions/0001_initial_schema.py`:
   - `revision = "0001"`, `down_revision = None`, `branch_labels = None`, `depends_on = None`.
   - Importar `Base` e `polaris.db.models` (efeito colateral de registrar todos os modelos).
   - `upgrade()`: `Base.metadata.create_all(bind=op.get_bind())`.
   - `downgrade()`: `Base.metadata.drop_all(bind=op.get_bind())`.
   - **Estratégia**: esta exceção é permitida só na migration inicial, porque ela é o snapshot completo das 17 tabelas e reduz drift manual. Migrations futuras usam operações Alembic explícitas (`op.create_table`, `op.add_column`, `batch_alter_table`, etc.), nunca `metadata.create_all`.

5. Validar:
   - `alembic upgrade head` contra um SQLite vazio (`sqlite:///:memory:` ou tempfile) cria todas as tabelas.
   - `pytest tests/integration/db -v` — todos os testes do Grupo 1 passam.
   - `ruff check polaris tests migrations` passa.

---

### Grupo 5 — Mapper genérico (um agente, paralelo ao Grupo 4)

**Tarefa:** implementar `polaris/db/mapper.py` até `tests/unit/db/test_mapper.py` (escrito no Grupo 1) passar inteiro. Não depende dos Models concretos — só do `Base` (Grupo 2).

1. Criar `polaris/db/mapper.py`:
   - `class MappingError(Exception): ...` (mensagens descritivas para cada caso).
   - `class Mapper(Generic[M, E])` com `M = TypeVar("M", bound=Base)` e `E = TypeVar("E")`.
   - `ClassVar`s: `model: type[Base]`, `entity: type`, `relationships: dict[str, type[Mapper]] = {}`, `ignore_columns: frozenset[str] = frozenset()`, `_abstract: bool = True`.
   - `__init_subclass__`: detecta se a subclasse é concreta (define `model` e `entity` no próprio `__dict__`); se sim, marca `_abstract = False` e roda `_validate_alignment()`. Helper `_attr_set_on_class(cls, name)` que percorre o MRO ignorando `Mapper`/`object`.
   - `_validate_alignment()` cobre todas as validações descritas no spec (entity dataclass, model SA mapper, cobertura bidirecional, ignore_columns conhecido, relationships declaradas e tipo Mapper, type compatibility via `column.type.python_type`).
   - `to_entity(row) -> E` converte ORM → entity (copia colunas + walks relationships).
   - `to_model(entity, row=None) -> M`: se `row=None`, cria novo Model com colunas + relationships (filhos via Mapper aninhado); se `row` fornecido, atualiza **só colunas** in-place — relationships ficam intactas (sync de filhos é responsabilidade explícita do repository). Checagem de `isinstance` antes de converter; se `_abstract`, levanta `MappingError`. Helper interno `_convert_related(value, fn)` lida com `None`, lista e singular.
   - Helpers `_strip_optional(t)` (extrai `T` de `T | None` / `Optional[T]`), `_types_compatible(entity_t, column_t)` (igualdade ou subclasse bidirecional), `_format_type(t)` (nome amigável para mensagem de erro).

2. Modificar `polaris/db/__init__.py` para re-exportar `Mapper` e `MappingError`:
   ```python
   from polaris.db.mapper import Mapper, MappingError
   __all__ += ["Mapper", "MappingError"]
   ```

3. Validar:
   - `pytest tests/unit/db -v` — todos os testes do `test_mapper.py` passam.
   - `ruff check polaris tests` passa.

**Convenções obrigatórias do Mapper:**

- Validação corre em **import time** (`__init_subclass__`); nunca lazy. Razão: import quebra cedo, antes de qualquer query rodar.
- `Mapper` jamais aceita ou retorna `Model` em chamadas que cruzam fronteira da slice — quem importa Mapper já é repository.
- Sem comentários narrativos no helper; mensagens de erro carregam o porquê.

---

**Convenções obrigatórias (todos os grupos):**

- SQLAlchemy 2.x estilo declarativo (`Mapped[T]` + `mapped_column`).
- Models são anêmicos — sufixo `Model`, sem método de regra de negócio.
- Migrations com `render_as_batch=True` (pré-requisito para SQLite suportar `ALTER TABLE`).
- Sem comentários em modelos salvo onde uma escolha não é óbvia (ex.: por que `String(36)` para UUID).
- Nomes em inglês; sem strings traduzíveis no schema (i18n acontece em camada acima).
- `__tablename__` em snake_case casa exatamente o nome em `schema.md` (sem o sufixo `Model`).

---

## Condição de Conclusão

- Todos os critérios de aceitação do `spec.md` satisfeitos.
- `pytest tests/integration/db tests/unit/db` passa.
- `ruff check polaris tests migrations` passa.
- `alembic upgrade head` e `alembic downgrade base` rodam sem erro contra SQLite efêmero.
- `test_alembic_drift` confirma sincronia entre Models e migration head.
- `test_mapper` valida helper genérico (validação import time + conversão bidirecional).
- Atualizar `.specs/state.md`: setar `03_db_models_alembic` para `concluida`.
