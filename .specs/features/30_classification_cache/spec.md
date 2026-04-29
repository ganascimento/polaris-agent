# Feature 30 — classification_cache

## Objetivo

Entregar a **camada de cache de classificação de transação** sobre a tabela [`transaction_category_cache`](../../schema.md#transaction_category_cache) (já criada pela feature 03). Cada classificação — feita por LLM (feature 29) ou por correção do usuário (feature 34, futuro `correct_transaction_category`) — vira uma linha em `transaction_category_cache`, chaveada pela descrição normalizada. Hits no cache **pulam a chamada LLM**: economia direta de token, latência de ms vs. segundos.

A feature entrega 3 peças encadeadas:

1. **Slice DDD `classification/` ganha persistência** — repositório, mapper, e dataclass de domínio mínima (`TransactionCategoryCache`). Padrão alinhado com `expenses/` e `cards/`: dataclass magra, repository converte ORM↔entidade via Mapper genérico.
2. **Wrapper `CachedTransactionClassifier`** — decora o `TransactionClassifier` (feature 29) com lookup→fallback→write. Hit no cache: retorna `ClassificationResult(category=cache.category, confidence="high", source="cache_<llm|user_correction>")` sem LLM. Miss: chama `TransactionClassifier.classify(...)`, grava resultado no cache, devolve.
3. **Política de precedência por `source`** — `user_correction` > `llm`. Implementada via lógica explícita no service: ao gravar com `source=llm`, **não sobrescreve** linha existente com `source=user_correction`; ao gravar com `source=user_correction`, **sempre sobrescreve**. `hit_count` incrementa em todo SELECT que devolve hit (telemetria leve, alinhado com [schema.md](../../schema.md#transaction_category_cache)).

Conforme [PRD §5.2.2 Notas de design](../../prd.md#522-notas-de-design):

> Toda classificação (LLM ou correção do usuário) é persistida em `transaction_category_cache`, chaveada por descrição normalizada (lower + trim + strip de marcadores de parcela). Hit no cache **pula a chamada LLM** — economia direta de token. Correção do usuário tem precedência sobre cache de LLM e é injetada como **few-shot** (recentes K correções) no prompt do classificador, pra "ensinar" o modelo entre execuções.

A feature **não** implementa few-shot (feature 31 entrega `build_few_shot()` consumindo o repository desta feature). **Não** expõe a tool `correct_transaction_category` (feature 34); apenas fornece o método `record_user_correction(...)` que a tool consumirá. **Não** modifica o `TransactionClassifier` da feature 29 — entrega um wrapper independente que decora.

Slice `polaris/classification/` evolui de orchestration/adapter para "mini-CRUD" (CLAUDE.md "DDD incremental — promove a entidade adicionando métodos quando emergir invariante real"). Mantém-se sem `domain/services/` (nenhuma regra cross-entidade ainda); ganha `domain/transaction_category_cache.py` (dataclass magra), `mapper.py`, `repository.py`. O wrapper do classifier vai em `service.py` (já existe, é estendido).

Destrava: feature 31 (`build_few_shot` lê do repository), feature 32 (subscription classifier usa o mesmo padrão de cache mas em colunas diferentes — não reusa este cache), e features 19/22/23/24 podem (futuro próximo) chamar `CachedTransactionClassifier.classify(description)` em vez de `TransactionClassifier.classify(description)` quando a integração no caminho de ingestão for ligada (orquestração específica fica em features do bloco 1.4 quando a tool dispatcher existir; nesta feature entregamos só o componente).

---

## Referência nos Specs

- CLAUDE.md: "Slice DDD: `classification/` ‡"; "DDD incremental — promove adicionando métodos quando emergir invariante"; "Upsert é regra"; "Mapper.to_model preserva relationships ao atualizar" (irrelevante aqui — sem relationships); "Repositories cujo timestamp é set-once continuam usando `server_default`" — `created_at` aqui; `updated_at` é dual (DB + entity)
- prd.md: [§5.2.2 Notas de design](../../prd.md#522-notas-de-design) — fonte primária da política de cache + precedência; [§9.7 Correção de classificação](../../prd.md#97-correção-de-classificação--feedback-loop-pro-classificador) — fluxo de gravação `user_correction`
- schema.md: [`transaction_category_cache`](../../schema.md#transaction_category_cache) — PK `description_normalized`, enum `source`, `hit_count` int, timestamps; já populada por feature 03
- tools.md: [§6.1 grupo `expenses`](../../tools.md#61-grupo-expenses) — `correct_transaction_category` (feature 34) consumirá `record_user_correction`
- use_cases.md: §4 ("Cache hit: descrição já vista → categoria sem LLM"; "Correção do usuário (`'isso é transporte, não lazer'`) atualiza categoria + cache")

---

## Arquivos Envolvidos

**Criar:**

- `polaris/classification/domain/__init__.py`
- `polaris/classification/domain/transaction_category_cache.py`:
  - `@dataclass class TransactionCategoryCache`:
    - `description_normalized: str` (PK)
    - `category: TransactionCategory`
    - `source: CategoryCacheSource` (enum existente em `polaris/db/enums.py` — `llm | user_correction`)
    - `hit_count: int = 0`
    - `created_at: datetime | None = None` (populado pelo DB no insert; preenchido após flush)
    - `updated_at: datetime | None = None`
  - `__post_init__` validações: `description_normalized` strip não-vazio; `category` é `TransactionCategory` (Pydantic-style); `source` é `CategoryCacheSource`; `hit_count >= 0`
  - Sem métodos de regra de negócio (CRUD trivial — promove se invariante surgir)
- `polaris/classification/mapper.py`:
  - `class TransactionCategoryCacheMapper(Mapper[TransactionCategoryCacheModel, TransactionCategoryCache])`
  - Roundtrip: enum `category` é `String` no DB → entidade carrega `TransactionCategory(model.category)`; entidade → DB persiste `entity.category.value` (string)
  - `source` é `SQLEnum` no DB → roundtrip direto entre `CategoryCacheSource` enum members
- `polaris/classification/repository.py`:
  - `class TransactionCategoryCacheRepository`:
    - `def __init__(self, session: Session) -> None`
    - `def get(self, description_normalized: str) -> TransactionCategoryCache | None` — SELECT por PK
    - `def find_recent_corrections(self, *, limit: int) -> list[TransactionCategoryCache]` — SELECT `WHERE source = "user_correction" ORDER BY updated_at DESC LIMIT N`. Consumido por feature 31
    - `def increment_hit(self, description_normalized: str) -> None` — UPDATE `hit_count = hit_count + 1` por PK; flush; **não retorna entidade** (telemetria leve) e **não altera `updated_at`**, para cache hits não promoverem correções antigas no few-shot
    - `def upsert_llm(self, description_normalized: str, category: TransactionCategory) -> TransactionCategoryCache` — política: insere com `source=llm`; se já existe e `existing.source = user_correction`, **não sobrescreve** (retorna existing, log debug); se `existing.source = llm`, atualiza `category`/`updated_at` e mantém `hit_count`
    - `def upsert_user_correction(self, description_normalized: str, category: TransactionCategory, *, now: datetime | None = None) -> TransactionCategoryCache` — sempre sobrescreve `source=user_correction`, `category`, `updated_at=(now or datetime.now(UTC))`. Mantém `hit_count` existente (não reseta). Consumido por feature 34 indiretamente
- `polaris/classification/_cached_classifier.py`:
  - `class CachedTransactionClassifier`:
    - `def __init__(self, session: Session, *, inner: TransactionClassifier | None = None) -> None` — `inner` default `TransactionClassifier(session)`
    - `def classify(self, description: str, *, few_shot: list[FewShotExample] | None = None) -> ClassificationResult`:
      1. `normalized = normalize_description(description)`
      2. Se `normalized == ""` → delega ao inner classifier (que já tem fallback empty-description)
      3. `cache_repo.get(normalized)` → se hit, `repo.increment_hit(normalized)`, retorna `ClassificationResult(category=cache.category, confidence="high", description_normalized=normalized, source=f"cache_{cache.source.value}")` (`source` strings são `cache_llm` ou `cache_user_correction` — diferenciam a origem do hit)
      4. Miss → `inner.classify(description, few_shot=few_shot)` → se `result.source == "llm"` (sucesso real, não fallback), `repo.upsert_llm(normalized, result.category)`. Se `result.source == "fallback"`, **não persiste** no cache (não queremos cacherar `other` defaultado)
      5. Retorna o resultado do inner (não modificado — `source` permanece `"llm"` ou `"fallback"`)
- `polaris/classification/service.py` (estender):
  - Re-exportar `CachedTransactionClassifier`
  - Adicionar nada à classe `TransactionClassifier` — feature 29 entregou completa
- `polaris/classification/__init__.py` (estender) — re-exporta:
  - `CachedTransactionClassifier`, `TransactionCategoryCache`, `TransactionCategoryCacheRepository`, `TransactionCategoryCacheMapper`, `CategoryCacheSource`
- `tests/unit/classification/test_cache_domain.py`
- `tests/integration/classification/test_cache_repository.py`
- `tests/integration/classification/test_cached_classifier.py`

**Modificar:**

- `polaris/classification/service.py` — adicionar import + re-export de `CachedTransactionClassifier`. Não modificar `TransactionClassifier` ou `ClassificationResult`
- `polaris/db/models/transaction_category_cache.py` — verificar (criado pela feature 03); **sem alteração** se já tem `description_normalized` PK, `category String`, `source SQLEnum(CategoryCacheSource)`, `hit_count int default 0`, `created_at`/`updated_at` com `server_default`/`onupdate`

---

## Critérios de Aceitação

**Domínio `TransactionCategoryCache`**

- [ ] `__post_init__` rejeita `description_normalized=""` ou só whitespace (`InvalidCacheEntryError` ou `ValueError`)
- [ ] `__post_init__` rejeita `hit_count < 0`
- [ ] `category` armazenado como `TransactionCategory` enum (não string); `source` como `CategoryCacheSource` enum
- [ ] `created_at`/`updated_at` aceitam `None` (pré-persist) e `datetime` aware (pós-persist)
- [ ] **Sem ORM, sem framework, sem I/O** no domain — verificável por smoke test
- [ ] Sem métodos de regra (dataclass magra; CLAUDE.md "promova adicionando método quando regra ficar visível")

**Mapper**

- [ ] `to_entity(model)`: `description_normalized`, `hit_count`, timestamps mapeados direto; `category` string convertida via `TransactionCategory(model.category)`; `source` mapeado direto (já é enum no model)
- [ ] `to_model(entity)`: novo `Model` com `category=entity.category.value`, `source=entity.source` (enum members são compatíveis com SQLEnum)
- [ ] `to_model(entity, row=existing)`: sincroniza colunas mutáveis (`category`, `source`, `hit_count`); **não toca `created_at`** (preserva original)

**Repository — `get`**

- [ ] `get("netflix.com")` quando linha existe → entidade com 5 campos populados, `category` é `TransactionCategory`
- [ ] `get("inexistente")` → `None`
- [ ] **Não incrementa `hit_count`** — repository é função pura de leitura; service decide quando contar
- [ ] Case-sensitive: `get("Netflix.com") != get("netflix.com")` — caller é responsável por normalizar antes (feature 29 já normaliza, e repos só recebem `description_normalized`)

**Repository — `find_recent_corrections`**

- [ ] Retorna `list[TransactionCategoryCache]` com `source = user_correction`
- [ ] Ordenado por `updated_at DESC` (mais recente primeiro)
- [ ] Limitado por `limit` (param obrigatório)
- [ ] `find_recent_corrections(limit=0)` → `[]` (zero hits)
- [ ] Quando há mais de `limit` linhas válidas, retorna exatamente `limit`
- [ ] Quando há linhas com `source = llm`, **excluídas** do resultado

**Repository — `increment_hit`**

- [ ] `increment_hit("netflix.com")` em linha existente → `hit_count += 1`; `updated_at` mantido exatamente como estava (implementar com `updated_at=TransactionCategoryCacheModel.updated_at` no UPDATE para neutralizar `onupdate`)
- [ ] `increment_hit("inexistente")` → no-op silencioso (`UPDATE ... WHERE pk = 'inexistente'` não atinge linhas; sem erro). Razão: increment é telemetria; race com delete é raro e acceptable
- [ ] Consecutivos: 3 increments → `hit_count` final é `inicial + 3`
- [ ] Retorna `None` (sem retorno explícito; é fire-and-forget)

**Repository — `upsert_llm`**

- [ ] Linha não existe → INSERT com `source=llm`, `category=<param>`, `hit_count=0`, `created_at`/`updated_at` populados pelo DB
- [ ] Linha existe com `source=llm` → UPDATE `category=<novo>`, `updated_at` (onupdate); `hit_count` preservado; `source` mantém `llm`
- [ ] Linha existe com `source=user_correction` → **NO-OP** (retorna entidade existente sem mexer); log `debug("cache: refusing llm overwrite of user_correction for {}", description_normalized)`
- [ ] Implementação via SELECT-then-INSERT/UPDATE explícito (mesmo padrão da feature 22 — repos com lógica condicional não usam upsert dialect-level porque a regra de precedência é específica do domínio)

**Repository — `upsert_user_correction`**

- [ ] Linha não existe → INSERT com `source=user_correction`
- [ ] Linha existe (qualquer `source`) → UPDATE `category`, `source=user_correction`, `updated_at=now()`; `hit_count` preservado
- [ ] Sempre retorna a entidade resultante (created ou updated)

**Wrapper `CachedTransactionClassifier`**

- [ ] **Hit `source=llm`**: retorna `ClassificationResult(category=cache.category, confidence="high", description_normalized=norm, source="cache_llm")`; `inner.classify` **nunca chamado**; `repo.increment_hit(norm)` invocado 1×
- [ ] **Hit `source=user_correction`**: idem mas `source="cache_user_correction"`
- [ ] **Miss + LLM sucesso**: chama `inner.classify(description, few_shot=few_shot)`; retorna o resultado do inner; `repo.upsert_llm(norm, result.category)` invocado 1×
- [ ] **Miss + LLM fallback** (`source="fallback"`): retorna o resultado do inner; **não persiste** no cache (não queremos contaminar cache com `other` defaultado)
- [ ] **Empty description**: delega direto ao inner sem tocar repo; resultado do inner já é fallback `(other, low, "", "fallback")`
- [ ] `few_shot` propaga inalterado para o inner (consumido pela feature 31 quando ela injeta a lista)
- [ ] `BudgetExceededError` propaga (do inner) — wrapper não captura
- [ ] **Exceções do repo** (DB indisponível) propagam — não mascarar bugs de DB. Caller (futuro orquestrador) decide UX
- [ ] Wrapper expõe `inner` como atributo (testes inspecionam) — não obrigatório para API, mas conveniente

**Tests (unit — `test_cache_domain.py`)**

- [ ] `test_cache_post_init_rejects_empty_description`
- [ ] `test_cache_post_init_rejects_whitespace_description`
- [ ] `test_cache_post_init_rejects_negative_hit_count`
- [ ] `test_cache_holds_transaction_category_enum`
- [ ] `test_cache_holds_category_cache_source_enum`
- [ ] `test_cache_domain_has_no_orm_dependency` — validar de forma local ao módulo (ex.: inspecionar imports do arquivo ou recarregar em processo isolado); não usar `assert "sqlalchemy" not in sys.modules`, pois a suíte pode já ter importado SQLAlchemy antes desse teste

**Tests (integration — `test_cache_repository.py`)**

- [ ] `test_get_returns_none_when_missing`
- [ ] `test_get_returns_entity_when_present`
- [ ] `test_get_does_not_increment_hit_count`
- [ ] `test_increment_hit_increments_count`
- [ ] `test_increment_hit_noop_when_missing`
- [ ] `test_upsert_llm_inserts_when_missing`
- [ ] `test_upsert_llm_updates_when_existing_llm`
- [ ] `test_upsert_llm_preserves_user_correction` — pre-popula `source=user_correction, category=transport`; chama `upsert_llm(category=leisure_and_personal)` → SELECT continua `(transport, user_correction)`; nenhum side-effect além do log debug
- [ ] `test_upsert_user_correction_inserts_when_missing`
- [ ] `test_upsert_user_correction_overwrites_llm`
- [ ] `test_upsert_user_correction_overwrites_existing_correction` — segunda correção atualiza `category` e `updated_at`
- [ ] `test_upsert_preserves_hit_count_on_update`
- [ ] `test_find_recent_corrections_ordered_desc`
- [ ] `test_find_recent_corrections_excludes_llm`
- [ ] `test_find_recent_corrections_limit_respected`
- [ ] `test_find_recent_corrections_empty_returns_empty_list`
- [ ] `test_repository_does_not_commit` — fixture session, chamar repo, rollback → 0 changes (prova UoW)

**Tests (integration — `test_cached_classifier.py`)**

- [ ] `test_cached_classify_hit_llm_skips_inner` — pre-popular cache com `("netflix.com", subscriptions, llm)`; mock `inner.classify` raise se chamado; `wrapper.classify("Netflix.com")` → `(subscriptions, "high", "netflix.com", "cache_llm")`; `inner.classify` nunca chamado
- [ ] `test_cached_classify_hit_user_correction_skips_inner` — idem com `source=user_correction`; `result.source == "cache_user_correction"`
- [ ] `test_cached_classify_hit_increments_hit_count` — pre-popular `hit_count=5`; após 1 classify hit, SELECT mostra `hit_count=6`
- [ ] `test_cached_classify_miss_calls_inner_and_persists` — cache vazio; mock inner retorna `(food, high, "uber eats", "llm")`; após classify, cache tem linha `(uber eats, food, llm)`; `result.source == "llm"`
- [ ] `test_cached_classify_miss_with_fallback_does_not_persist` — mock inner retorna `(other, low, "x", "fallback")`; após classify, cache **não** contém `"x"`
- [ ] `test_cached_classify_empty_description_skips_repo` — mock repo (spy); chamar `classify("")`; `repo.get` nunca chamado, inner devolve fallback diretamente
- [ ] `test_cached_classify_passes_few_shot_to_inner` — mock inner; passar `few_shot=[ex1, ex2]`; verificar inner recebeu lista
- [ ] `test_cached_classify_propagates_budget_exceeded` — mock inner levanta `BudgetExceededError` em miss → propaga
- [ ] `test_cached_classify_does_not_commit` — fixture session, chamar wrapper, rollback → 0 changes em cache (prova UoW)
- [ ] `pytest tests/unit/classification tests/integration/classification` passa
- [ ] `ruff check polaris tests` passa

**Convenções**

- [ ] Slice `classification/` adquire `domain/`, `mapper.py`, `repository.py` — promovida de orchestration/adapter para mini-CRUD
- [ ] Domain é Python puro (dataclass)
- [ ] Repository converte ORM↔entidade via Mapper
- [ ] Service / wrapper não comita — entrypoint comita
- [ ] `TransactionCategory` validation via Pydantic / dataclass `__post_init__`
- [ ] Code em inglês
- [ ] Logs em inglês via `loguru`
- [ ] Sem `print`

---

## Fora do Escopo

- **Modificação do `TransactionClassifier` (feature 29)** — fora; wrapper decora sem tocar.
- **`build_few_shot()` que constrói a lista para o classifier** — feature [`31_few_shot_corrections`](../31_few_shot_corrections/spec.md). Esta feature entrega `find_recent_corrections(limit)`; aquela usa para alimentar `few_shot=[...]`.
- **Tool `correct_transaction_category`** — feature [`34_tools_expenses`](../../state.md). Esta feature entrega `record_user_correction` (via `upsert_user_correction`); aquela tool consome.
- **Re-classificação em batch** quando o usuário corrige uma transação genérica e quer reclassificar passes anteriores — fora.
- **Cache TTL / expiração** — fora; cache não expira no MVP. Re-classificação manual via correção do usuário sobrescreve.
- **Invalidação por `TAXONOMY_VERSION` mudar** — fora; placeholder em feature 28. Quando taxonomia evoluir, fazer migration que limpa cache.
- **Pre-população do cache com regras heurísticas** ("NETFLIX" → subscriptions sem LLM) — fora; PRD §5.2.2 é claro: "sem fine-tuning no MVP" e cache vai sendo construído organicamente.
- **Subscription subcategorizer cache** — feature 32 entrega cache **separado** se for o caso, ou roda sem cache. Esta feature só cobre `category` (taxonomia §5.2.1).
- **Métricas detalhadas de hit-rate** — `hit_count` é a única telemetria. CLI `polaris stats --cache` é feature futura.
- **Confidence threshold para cachear** — fora; cacheamos todo `source=llm` que não foi `fallback`. Se LLM devolver `confidence=low`, ainda assim cacheamos — o usuário corrige depois e a correção sobrepõe.
