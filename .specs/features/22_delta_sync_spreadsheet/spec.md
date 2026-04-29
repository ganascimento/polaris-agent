# Feature 22 — delta_sync_spreadsheet

## Objetivo

Entregar o algoritmo de **carga delta** da planilha de gastos fixos contra `fixed_expense_template`. Recebe `SpreadsheetParseResult` da feature 19 e decide, por linha, se cria template novo, atualiza `default_value` de existente, ou marca como `active = false` (sumiu da planilha). Match por descrição usa **embeddings semânticos** com fallback para match exato `lower(description)`. Casos ambíguos (vários templates próximos no embedding) são reportados como `pending_questions` — feature 25 cuida da pergunta no chat.

Esta feature **introduz a slice DDD `polaris/expenses/`** — primeira slice rica do bloco 1.2. Layout completo conforme CLAUDE.md (e exemplar `cards/`):

```
polaris/expenses/
├── domain/
│   ├── fixed_expense_template.py   # Aggregate root
│   ├── exceptions.py                # Erros de domínio
│   └── services/
│       └── delta_sync_planner.py    # Domain service: decide create/update/disable
├── repository.py                    # FixedExpenseTemplateRepository
├── service.py                       # ExpensesService (orquestra delta sync)
├── mapper.py                        # FixedExpenseTemplateMapper
└── __init__.py
```

A feature **não cria** entries de `fixed_expense_entry` (responsabilidade da feature 27). Não persiste embeddings (calculados on-the-fly; não há tabela de embedding no MVP). Não pergunta no chat (feature 25). Não classifica categoria (feature 29 — templates criados aqui usam `category="other"` porque a coluna é obrigatória; classificador roda depois).

Conforme [PRD §5.1.1](../../prd.md#511-entrada-de-gastos-fixos--lista-mestra) e [schema.md "Carga delta de planilha"](../../schema.md#carga-delta-de-planilha):

- Linha **ainda presente** → mantém `active = true`, atualiza `default_value` se mudou
- Linha **sumiu** → `active = false`, `disabled_at = now()`
- Linha **nova** → cria com `active = true`
- Match ambíguo (similaridade entre `[ambiguous_lower, threshold)` ou múltiplos hits) → `pending_question` para feature 25 resolver

Persistência via **upsert** ([schema.md "Padrão de persistência por chave única"](../../schema.md#chaves-únicas-constraints)) — a UNIQUE `(lower(description))` em `fixed_expense_template` é o conflict target.

Destrava: feature 25 (consome `pending_questions`), e features que dependem de `expenses/` slice (27 reusa o aggregate; futuras 34 `tools_expenses`).

---

## Referência nos Specs

- CLAUDE.md: "Slice DDD: `expenses/`" (placeholder ‡); "Camadas — controller/service/domain/repository"; "Layout interno de uma slice (DDD)"; "Mapper.to_model preserva relationships ao atualizar"; "Slice DDD exemplar: `polaris/cards/`"
- prd.md: [§5.1.1 Entrada de gastos fixos — lista mestra](../../prd.md#511-entrada-de-gastos-fixos--lista-mestra) — fonte primária; carga delta com embeddings; ambíguo → pergunta no chat; [§9.1 Onboarding](../../prd.md#91-onboarding-inicial--primeiro-upload-da-planilha)
- schema.md: [`fixed_expense_template`](../../schema.md#fixed_expense_template) — colunas (`active`, `disabled_at`, `default_value`, `kind`, `category`); UNIQUE `(lower(description))`; "Carga delta de planilha" (regras formais)
- tools.md: — (consumido pelo orquestrador via futuras tools `expenses` da feature 34, não direto)
- use_cases.md: §3 ("Carga delta da planilha (criar / atualizar / marcar inativo) via embeddings semânticos"; "Confirmação no chat de itens ambíguos")

---

## Arquivos Envolvidos

**Criar:**

- `polaris/expenses/__init__.py` — re-exporta `FixedExpenseTemplate`, `FixedExpenseTemplateRepository`, `ExpensesService`, `DeltaSyncResult`, exceções
- `polaris/expenses/domain/__init__.py`
- `polaris/expenses/domain/fixed_expense_template.py`:
  - `@dataclass class FixedExpenseTemplate`: `id: UUID | None`, `description: str`, `category: str`, `due_day: int`, `default_value: Decimal`, `kind: ExpenseKind` (enum em `polaris/db/enums.py`), `subscription_subcategory: SubscriptionSubcategory | None`, `commitment_id: UUID | None`, `active: bool`, `created_at: datetime | None`, `disabled_at: datetime | None`, `ingestion_id: UUID | None`
  - Métodos: `disable(now: datetime) -> None`, `reactivate() -> None`, `update_default_value(new: Decimal) -> bool` (retorna se mudou), `__post_init__` validações (description não vazia, due_day 1-31, default_value > 0)
- `polaris/expenses/domain/exceptions.py`:
  - `class TemplateAlreadyActiveError(Exception)`, `class TemplateAlreadyDisabledError(Exception)`, `class InvalidTemplateError(Exception)`
- `polaris/expenses/domain/services/__init__.py`
- `polaris/expenses/domain/services/delta_sync_planner.py`:
  - `@dataclass class DeltaDecision`: `action: Literal["create", "update_value", "disable", "noop", "ambiguous"]`, `parsed_row: ParsedFixedExpenseRow | None`, `existing_template: FixedExpenseTemplate | None`, `candidates: list[FixedExpenseTemplate]` (para ambiguous), `similarity_score: float | None`
  - `def plan_delta(*, parsed_rows: list[ParsedFixedExpenseRow], existing_templates: list[FixedExpenseTemplate], embedder: Embedder, exact_threshold: float = 1.0, fuzzy_threshold: float = 0.85, ambiguous_threshold: float = 0.70) -> list[DeltaDecision]`
  - **Função pura, sem I/O** — recebe templates já carregados e Embedder injetado
- `polaris/expenses/mapper.py`:
  - `class FixedExpenseTemplateMapper(Mapper[FixedExpenseTemplateModel, FixedExpenseTemplate])` — usa o helper genérico `polaris/db/mapper.py`
- `polaris/expenses/repository.py`:
  - `class FixedExpenseTemplateRepository`:
    - `def list_active(self) -> list[FixedExpenseTemplate]`
    - `def list_all(self) -> list[FixedExpenseTemplate]`
    - `def find_by_description(self, description: str) -> FixedExpenseTemplate | None` — case-insensitive, exato
    - `def upsert(self, template: FixedExpenseTemplate) -> FixedExpenseTemplate` — usa `polaris.db.upsert.upsert_returning` com conflict_target `lower(description)`; retorna entidade reidratada (com `id` e `created_at` populados se created)
    - `def save(self, template: FixedExpenseTemplate) -> FixedExpenseTemplate` — variante para update direto por `id` (não usa upsert)
- `polaris/expenses/service.py`:
  - `@dataclass class DeltaSyncResult`: `created: list[FixedExpenseTemplate]`, `updated: list[FixedExpenseTemplate]`, `disabled: list[FixedExpenseTemplate]`, `unchanged: list[FixedExpenseTemplate]`, `pending_questions: list[PendingQuestion]`
  - `@dataclass class PendingQuestion`: `parsed_row: ParsedFixedExpenseRow`, `candidates: list[FixedExpenseTemplate]`, `kind: Literal["ambiguous_match"]`
  - `class ExpensesService`:
    - `def __init__(self, session: Session, embedder: Embedder | None = None) -> None`
    - `def apply_spreadsheet_delta(self, parse_result: SpreadsheetParseResult, *, ingestion_id: UUID | None = None, now: datetime | None = None) -> DeltaSyncResult`
- `polaris/expenses/_embeddings.py`:
  - `class Embedder(Protocol)`: `def embed(self, texts: list[str]) -> list[list[float]]`
  - `class HashingEmbedder` — implementação determinística baseada em hash de tokens (similaridade via cosseno em vetores esparsos), **default** quando OpenAI/voyage não disponível. Não é state-of-the-art mas é zero-cost e suficiente para variações de grafia simples (`"Aluguel"` vs. `"aluguel apto"`)
  - `class LLMEmbedder` — wrapper opcional sobre `langchain.embeddings` (OpenAI etc.). **Não usado por padrão no MVP**: ativação requer feature futura; o MVP usa `HashingEmbedder`
  - `def cosine_similarity(a: list[float], b: list[float]) -> float`
- `tests/unit/expenses/test_fixed_expense_template_domain.py` — domain só
- `tests/unit/expenses/test_delta_sync_planner.py` — planner com embedder mockável
- `tests/integration/expenses/test_repository.py` — Mapper + repo + upsert
- `tests/integration/expenses/test_delta_sync.py` — service end-to-end com SQLite efêmero

**Modificar:**

- `polaris/db/enums.py` — adicionar `class ExpenseKind(str, Enum)` com `recurring | long_term` e `class SubscriptionSubcategory(str, Enum)` com `streaming | gym | saas | news | app_subscription | other` (o segundo pode já existir; verificar; se já criado pela feature 03, não duplicar)
- `polaris/db/models/fixed_expense_template.py` — verificar que `active`, `disabled_at`, `kind`, `subscription_subcategory`, `commitment_id`, `ingestion_id` existem (deve estar correto desde feature 03; só validar)
- `polaris/db/models/fixed_expense_template.py` — adicionar `relationship`s só se necessário pelo Mapper

---

## Critérios de Aceitação

**Domínio `FixedExpenseTemplate`**

- [ ] `__post_init__` valida: `description` strip não-vazio (`InvalidTemplateError("description is required")`), `1 <= due_day <= 31`, `default_value > 0`, `kind = long_term ⇒ commitment_id is not None` (consistente com [schema.md invariantes](../../schema.md#templates-e-entries))
- [ ] `disable(now)`: levanta `TemplateAlreadyDisabledError` se já `active=False`; senão `active=False`, `disabled_at=now`
- [ ] `reactivate()`: levanta `TemplateAlreadyActiveError` se já `active=True`; senão `active=True`, `disabled_at=None`
- [ ] `update_default_value(new)`: muda `default_value` e retorna `True` se diferente; retorna `False` (sem mudança) se igual
- [ ] **Sem ORM, sem framework, sem I/O** no domain — verificável por `import polaris.expenses.domain.fixed_expense_template; assert "sqlalchemy" not in sys.modules` (smoke)

**Planner (domain service)**

- [ ] `plan_delta` retorna **um `DeltaDecision` por parsed_row** + **uma `DeltaDecision` por template existente que sumiu** (action `disable` ou `noop` se já `active=False`)
- [ ] Match exato `lower(parsed.description) == lower(existing.description)`:
  - Se `parsed.value != existing.default_value` → `action="update_value"`
  - Se igual e `existing.active` → `action="noop"`
  - Se `existing.active=False` → `action="noop"` e warning/log informativo. Reativação automática fica fora do MVP para evitar reativar um template descontinuado sem confirmação explícita.
- [ ] Match exato falha → tenta embedding:
  - Calcular embedding de `parsed.description` e de **todos** os `existing_templates` (active **ou** inactive)
  - Maior similaridade `>= fuzzy_threshold` (default 0.85) **e** sem outro template com similaridade dentro de `0.05` do top → `action="update_value"` (ou `noop` se valor igual)
  - Maior similaridade `>= ambiguous_threshold` (default 0.70) → `action="ambiguous"`, `candidates` = templates com sim `>= ambiguous_threshold` ordenados desc
  - Nenhum acima de `ambiguous_threshold` → `action="create"`
- [ ] Para cada `existing_template` que **não foi referenciado** por nenhum match exato/fuzzy: `action="disable"` se `active=True`, `noop` se já `active=False`
- [ ] Função é **pura**: mesma entrada (rows + templates + embedder mock) produz mesma saída sempre
- [ ] `Embedder` é injetado — testes usam mock que retorna vetores controlados

**Mapper**

- [ ] `FixedExpenseTemplateMapper(Mapper[FixedExpenseTemplateModel, FixedExpenseTemplate])` herda do `polaris/db/mapper.py` (genérico)
- [ ] `to_entity(model)` mapeia todos os campos do schema; `kind` e `subscription_subcategory` ficam como enum Python (`ExpenseKind`/`SubscriptionSubcategory`)
- [ ] `to_model(entity)` cria novo `Model`; `to_model(entity, row=existing)` sincroniza colunas sem tocar relationships (segue padrão de [`notes.md` "Mapper.to_model preserva relationships"](../../notes.md))

**Repository**

- [ ] `FixedExpenseTemplateRepository(session)` recebe `Session` no `__init__`; **não cria** session
- [ ] `list_active()` → `select(FixedExpenseTemplateModel).where(active=True)` + Mapper
- [ ] `list_all()` → todos
- [ ] `find_by_description(desc)`: query `func.lower(...) == desc.lower()`; retorna `FixedExpenseTemplate` ou `None`
- [ ] `upsert(template)`: usa `polaris.db.upsert.upsert_returning(session, FixedExpenseTemplateModel, conflict_target=[...], values={...})`; retorna entidade. Quando entidade tem `id=None` (criação), upsert por `lower(description)`; quando tem `id` (update), também. **Upsert é idempotente.**
- [ ] `save(template)`: para casos onde `id` é conhecido e não há risco de conflict — usa `session.execute(update(...).where(id=...))` + flush; recarrega via Mapper

**Service**

- [ ] `ExpensesService.__init__(session, embedder=None)`: se `embedder=None`, usa `HashingEmbedder()` por default
- [ ] `apply_spreadsheet_delta(parse_result, ingestion_id=None, now=None)`:
  1. Carrega `existing = repo.list_all()`
  2. Chama `plan_delta(parsed_rows=parse_result.rows, existing_templates=existing, embedder=self.embedder)`
  3. Para cada decision:
     - `create` → cria `FixedExpenseTemplate(... ingestion_id=ingestion_id)`, `repo.upsert`, adiciona em `result.created`
     - `update_value` → `existing_template.update_default_value(parsed.value)` (se True, `repo.save`, adiciona em `result.updated`); se False (não mudou), `result.unchanged`
     - `disable` → `template.disable(now)`, `repo.save`, adiciona em `result.disabled`
     - `noop` → `result.unchanged`
     - `ambiguous` → adiciona em `result.pending_questions` (não persiste; feature 25 resolve depois)
  4. Logs por decision (info — `decision={action} desc={...}`); warnings em ambíguo
- [ ] **Service não comita** — entrypoint é responsável (CLAUDE.md "Transação / Unit of Work")
- [ ] **Service não importa `Model`** — só vê entidades

**Embeddings**

- [ ] `HashingEmbedder.embed([texts])`: tokeniza (`.lower().split()`), monta vetor sparse via `hash(token) % N` em buckets de tamanho 4096, normaliza L2; deterministic dado `texts`
- [ ] `cosine_similarity(a, b)`: dot product / (norm a * norm b); aceita vetores esparsos representados como `list[float]`
- [ ] `HashingEmbedder` produz `embed(["aluguel"])` ≈ `embed(["aluguel"])` (similaridade 1.0); `embed(["aluguel apto"])` similar a `embed(["aluguel"])` (similaridade > 0.5 — verificável)
- [ ] `LLMEmbedder` esqueleto existe mas **não é usado**; documentar no docstring que ativação requer feature futura

**Tests (unit)**

- [ ] `test_template_post_init_rejects_empty_description`
- [ ] `test_template_post_init_rejects_invalid_due_day` — 0, 32, -1
- [ ] `test_template_post_init_rejects_zero_or_negative_value`
- [ ] `test_template_post_init_long_term_requires_commitment_id`
- [ ] `test_template_disable_marks_inactive_with_timestamp`
- [ ] `test_template_disable_already_disabled_raises`
- [ ] `test_template_reactivate_marks_active_clears_timestamp`
- [ ] `test_template_update_default_value_returns_true_on_change`
- [ ] `test_template_update_default_value_returns_false_on_same_value`
- [ ] `test_planner_create_when_no_match`
- [ ] `test_planner_noop_when_exact_match_same_value`
- [ ] `test_planner_update_value_when_exact_match_different_value`
- [ ] `test_planner_update_value_via_fuzzy_match` — embedder mock retorna similaridade 0.92 entre "aluguel" e "aluguel apto"; valor diferente → update
- [ ] `test_planner_ambiguous_when_two_candidates_close_in_similarity` — top 2 com sim 0.88 e 0.86 → ambiguous, ambos em `candidates`
- [ ] `test_planner_disable_when_template_missing_from_parse`
- [ ] `test_planner_noop_disable_when_already_inactive`
- [ ] `test_planner_pure_function_no_session_imports`

**Tests (integration)**

- [ ] `test_repository_upsert_creates_template_with_uuid` — Mapper roundtrip
- [ ] `test_repository_upsert_updates_existing_by_lower_description` — duas chamadas com "Aluguel" e "aluguel" → 1 row
- [ ] `test_repository_list_active_excludes_disabled`
- [ ] `test_repository_find_by_description_case_insensitive`
- [ ] `test_repository_save_updates_existing_in_place` — não cria nova linha
- [ ] `test_service_apply_delta_creates_new_template_for_new_row`
- [ ] `test_service_apply_delta_updates_value_for_changed_row`
- [ ] `test_service_apply_delta_disables_missing_row`
- [ ] `test_service_apply_delta_noop_when_unchanged`
- [ ] `test_service_apply_delta_returns_pending_question_for_ambiguous` — gerar 2 templates próximos no embedder; resultado tem `pending_questions` com 2 candidates
- [ ] `test_service_apply_delta_attaches_ingestion_id` — verificar que coluna `ingestion_id` foi salva
- [ ] `test_service_does_not_commit` — fixture sessão, chamar service, fazer `session.rollback()`, query → 0 rows (prova que service não commitou)
- [ ] `test_service_caller_commit_persists_changes` — fixture sessão, service, `session.commit()`, query → N rows
- [ ] `test_hashing_embedder_identical_text_full_similarity` — similaridade entre embed("aluguel") e embed("aluguel") ≈ 1.0
- [ ] `test_hashing_embedder_similar_text_partial_similarity` — embed("aluguel") vs embed("aluguel apto") > 0.4
- [ ] `test_hashing_embedder_dissimilar_text_low_similarity` — embed("aluguel") vs embed("internet") < 0.3
- [ ] `pytest tests/unit/expenses tests/integration/expenses` passa
- [ ] `ruff check polaris tests` passa

**Convenções**

- [ ] Slice DDD completo: `domain/`, `repository.py`, `service.py`, `mapper.py` — segue exemplar `polaris/cards/`
- [ ] Domain é **Python puro** (sem SQLAlchemy, sem LangChain, sem Pydantic — dataclass)
- [ ] Service não importa `Model`; só vê entidades
- [ ] Service não chama `session.commit()` ou `session.rollback()`
- [ ] Repository converte ORM ↔ entidade via `Mapper`
- [ ] `Decimal` em monetários
- [ ] Code em inglês

---

## Fora do Escopo

- **Materialização de entries** — feature [`27_monthly_materialization`](../27_monthly_materialization/spec.md). Aqui só mexemos no template.
- **Confirmação no chat** para `pending_questions` — feature [`25_ingestion_inline_confirmation`](../25_ingestion_inline_confirmation/spec.md). Service entrega o conjunto; orquestrador formata.
- **Classificação de `category`** — feature [`29_transaction_classifier`](../../state.md). Templates criados aqui ficam com `category="other"` porque `fixed_expense_template.category` é obrigatório; o classificador substitui depois.
- **Detecção de `kind` (recurring vs. long_term)** e `commitment_id` — fora; default `recurring`. Distinção via chat depois.
- **Embedding LLM real** (OpenAI/voyage) — `LLMEmbedder` esqueleto entregue; ativação fica para iteração futura (env-driven).
- **Tabela de embeddings persistida** — fora; PRD não pede; cálculo on-the-fly é OK para 100s de templates.
- **Reativação automática de template inativo que voltou na planilha** — caso fora do MVP; pode ser tratado como `noop` + warning.
- **Ingestão via texto/áudio direto no chat** ("Adiciona aluguel 2500 vence dia 10") — feature do bloco 1.4 (`tools_expenses`); não aqui.
- **`ingestion_log`** — feature [`26_ingestion_log`](../26_ingestion_log/spec.md). Aqui só recebemos `ingestion_id` e referenciamos.
- **Persistência atômica em transação única com `ingestion_log`** — entrypoint coordena (CLAUDE.md UoW); aqui assumimos session viva.
