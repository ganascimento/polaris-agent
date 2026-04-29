# Tasks — Feature 30: classification_cache

## Antes de Começar

Leia antes de escrever qualquer linha:

- `.specs/features/30_classification_cache/spec.md`
- `.specs/features/28_taxonomy_enum/spec.md` — `TransactionCategory` enum
- `.specs/features/29_transaction_classifier/spec.md` — `TransactionClassifier`, `ClassificationResult`, `normalize_description`, `FewShotExample`
- `CLAUDE.md`:
  - "Slice DDD: `classification/` ‡" — esta feature **promove** a slice (ganha `domain/`, `mapper.py`, `repository.py`)
  - "DDD incremental — promove a entidade adicionando métodos quando emergir invariante real"
  - "Repositories preservam timestamp set-once via `server_default`; mutáveis via entidade gera `datetime.now(UTC)`" — `created_at` aqui é set-once; `updated_at` é mutável (DB onupdate suficiente)
  - "Mapper.to_model preserva relationships ao atualizar"
- `.specs/prd.md` [§5.2.2 Notas de design](../../prd.md#522-notas-de-design); [§9.7 Correção de classificação](../../prd.md#97-correção-de-classificação--feedback-loop-pro-classificador)
- `.specs/schema.md` [`transaction_category_cache`](../../schema.md#transaction_category_cache) — colunas e PK
- `polaris/db/models/transaction_category_cache.py` — model existente (feature 03)
- `polaris/db/enums.py::CategoryCacheSource` — `llm | user_correction`
- `polaris/cards/mapper.py` ou `polaris/expenses/mapper.py` — exemplo de uso do `Mapper` genérico
- `polaris/db/mapper.py` — helper genérico
- `polaris/expenses/repository.py` — exemplo de repo SELECT-then-modify (feature 22 documentou no notes.md)

Não ler:

- Specs 31, 32 (consumidoras / paralelas)
- Spec 34 (tools_expenses futura)

---

## Plano de Execução

TDD aplica — domínio, repo com lógica de precedência, e wrapper de classifier com 3 caminhos (hit/miss-success/miss-fallback).

- **Grupo 1 — testes** (sequencial, **pausa para aprovação**): unit + integration.
- **Grupo 2 — domain + mapper + repository** (paralelo com 3): puros + DB.
- **Grupo 3 — `CachedTransactionClassifier`** (depende de 2): orquestração de cache + classifier.

---

### Grupo 1 — Testes (um agente)

**Tarefa:** escrever testes — sem implementar.

1. Estrutura:
   - `tests/unit/classification/test_cache_domain.py`
   - `tests/integration/classification/test_cache_repository.py`
   - `tests/integration/classification/test_cached_classifier.py`

2. Cobertura conforme spec.md "Tests (unit)" e "Tests (integration)". Mockar `TransactionClassifier` via `pytest-mock` em `test_cached_classifier.py`:
   - Construtor permite injeção (`CachedTransactionClassifier(session, inner=mock)`)
   - Mock de `classify` com `Mock(spec=TransactionClassifier)` e `mock.classify.return_value = ClassificationResult(...)`

3. Testes de DB usam `integration_db_session` da `conftest.py` (criado pela feature 03/70).

4. **Parar após criar testes.** Aguardar aprovação.

---

### Grupo 2 — Domain + Mapper + Repository (um agente, paralelo com 3, após aprovação)

**Tarefa:** implementar a camada de persistência da slice.

1. `polaris/classification/domain/__init__.py` (vazio).

2. `polaris/classification/domain/transaction_category_cache.py`:
   ```python
   from dataclasses import dataclass, field
   from datetime import datetime

   from polaris.db.enums import CategoryCacheSource, TransactionCategory


   @dataclass
   class TransactionCategoryCache:
       description_normalized: str
       category: TransactionCategory
       source: CategoryCacheSource
       hit_count: int = 0
       created_at: datetime | None = None
       updated_at: datetime | None = None

       def __post_init__(self) -> None:
           if not self.description_normalized or not self.description_normalized.strip():
               raise ValueError("description_normalized must be non-empty")
           if self.hit_count < 0:
               raise ValueError("hit_count must be >= 0")
           if not isinstance(self.category, TransactionCategory):
               raise ValueError(
                   f"category must be TransactionCategory, got {type(self.category)}"
               )
           if not isinstance(self.source, CategoryCacheSource):
               raise ValueError(
                   f"source must be CategoryCacheSource, got {type(self.source)}"
               )
   ```

3. `polaris/classification/mapper.py`:
   ```python
   from polaris.classification.domain.transaction_category_cache import (
       TransactionCategoryCache,
   )
   from polaris.db.enums import CategoryCacheSource, TransactionCategory
   from polaris.db.mapper import Mapper
   from polaris.db.models.transaction_category_cache import (
       TransactionCategoryCacheModel,
   )


   class TransactionCategoryCacheMapper(
       Mapper[TransactionCategoryCacheModel, TransactionCategoryCache]
   ):
       model = TransactionCategoryCacheModel
       entity = TransactionCategoryCache

       def to_entity(
           self, model: TransactionCategoryCacheModel
       ) -> TransactionCategoryCache:
           return TransactionCategoryCache(
               description_normalized=model.description_normalized,
               category=TransactionCategory(model.category),
               source=model.source if isinstance(model.source, CategoryCacheSource)
               else CategoryCacheSource(model.source),
               hit_count=model.hit_count,
               created_at=model.created_at,
               updated_at=model.updated_at,
           )

       def to_model(
           self,
           entity: TransactionCategoryCache,
           *,
           row: TransactionCategoryCacheModel | None = None,
       ) -> TransactionCategoryCacheModel:
           if row is None:
               return TransactionCategoryCacheModel(
                   description_normalized=entity.description_normalized,
                   category=entity.category.value,
                   source=entity.source,
                   hit_count=entity.hit_count,
               )
           # Update in place — preserve created_at
           row.category = entity.category.value
           row.source = entity.source
           row.hit_count = entity.hit_count
           return row
   ```
   A assinatura real do `Mapper` genérico usa atributos `model` e `entity` (mesmo padrão de `polaris/cards/mapper.py` e `polaris/expenses/mapper.py`). Como `category` precisa converter `str` ↔ `TransactionCategory`, manter os métodos customizados acima.

4. `polaris/classification/repository.py`:
   ```python
   from datetime import datetime, timezone

   from loguru import logger
   from sqlalchemy import select, update
   from sqlalchemy.orm import Session

   from polaris.classification.domain.transaction_category_cache import (
       TransactionCategoryCache,
   )
   from polaris.classification.mapper import TransactionCategoryCacheMapper
   from polaris.db.enums import CategoryCacheSource, TransactionCategory
   from polaris.db.models.transaction_category_cache import (
       TransactionCategoryCacheModel,
   )


   class TransactionCategoryCacheRepository:
       def __init__(self, session: Session) -> None:
           self.session = session
           self.mapper = TransactionCategoryCacheMapper()

       def get(
           self, description_normalized: str
       ) -> TransactionCategoryCache | None:
           row = self.session.get(
               TransactionCategoryCacheModel, description_normalized
           )
           return self.mapper.to_entity(row) if row else None

       def find_recent_corrections(
           self, *, limit: int
       ) -> list[TransactionCategoryCache]:
           if limit <= 0:
               return []
           rows = (
               self.session.execute(
                   select(TransactionCategoryCacheModel)
                   .where(
                       TransactionCategoryCacheModel.source
                       == CategoryCacheSource.user_correction
                   )
                   .order_by(TransactionCategoryCacheModel.updated_at.desc())
                   .limit(limit)
               )
               .scalars()
               .all()
           )
           return [self.mapper.to_entity(r) for r in rows]

       def increment_hit(self, description_normalized: str) -> None:
           self.session.execute(
               update(TransactionCategoryCacheModel)
               .where(
                   TransactionCategoryCacheModel.description_normalized
                   == description_normalized
               )
               .values(
                   hit_count=TransactionCategoryCacheModel.hit_count + 1,
                   updated_at=TransactionCategoryCacheModel.updated_at,
               )
           )
           self.session.flush()

       def upsert_llm(
           self,
           description_normalized: str,
           category: TransactionCategory,
       ) -> TransactionCategoryCache:
           existing = self.session.get(
               TransactionCategoryCacheModel, description_normalized
           )
           if existing is not None:
               if existing.source == CategoryCacheSource.user_correction:
                   logger.debug(
                       "cache: refusing llm overwrite of user_correction for {}",
                       description_normalized,
                   )
                   return self.mapper.to_entity(existing)
               existing.category = category.value
               # source stays llm
               self.session.flush()
               return self.mapper.to_entity(existing)
           entity = TransactionCategoryCache(
               description_normalized=description_normalized,
               category=category,
               source=CategoryCacheSource.llm,
           )
           model = self.mapper.to_model(entity)
           self.session.add(model)
           self.session.flush()
           return self.mapper.to_entity(model)

       def upsert_user_correction(
           self,
           description_normalized: str,
           category: TransactionCategory,
           *,
           now: datetime | None = None,
       ) -> TransactionCategoryCache:
           effective_now = now or datetime.now(timezone.utc)
           existing = self.session.get(
               TransactionCategoryCacheModel, description_normalized
           )
           if existing is not None:
               existing.category = category.value
               existing.source = CategoryCacheSource.user_correction
               existing.updated_at = effective_now
               # hit_count preserved
               self.session.flush()
               return self.mapper.to_entity(existing)
           entity = TransactionCategoryCache(
               description_normalized=description_normalized,
               category=category,
               source=CategoryCacheSource.user_correction,
           )
           model = self.mapper.to_model(entity)
           model.updated_at = effective_now
           self.session.add(model)
           self.session.flush()
           return self.mapper.to_entity(model)
   ```

5. Validar:
   - `pytest tests/unit/classification/test_cache_domain.py tests/integration/classification/test_cache_repository.py -v` passa

---

### Grupo 3 — `CachedTransactionClassifier` (um agente, depende de 2)

**Tarefa:** implementar o wrapper que decora `TransactionClassifier` com cache.

1. `polaris/classification/_cached_classifier.py`:
   ```python
   from loguru import logger
   from sqlalchemy.orm import Session

   from polaris.classification._llm_classifier import FewShotExample
   from polaris.classification._normalization import normalize_description
   from polaris.classification.repository import (
       TransactionCategoryCacheRepository,
   )
   from polaris.classification.service import (
       ClassificationResult,
       TransactionClassifier,
   )


   class CachedTransactionClassifier:
       def __init__(
           self,
           session: Session,
           *,
           inner: TransactionClassifier | None = None,
       ) -> None:
           self.session = session
           self.inner = inner or TransactionClassifier(session)
           self.repo = TransactionCategoryCacheRepository(session)

       def classify(
           self,
           description: str,
           *,
           few_shot: list[FewShotExample] | None = None,
       ) -> ClassificationResult:
           normalized = normalize_description(description)
           if not normalized:
               return self.inner.classify(description, few_shot=few_shot)

           hit = self.repo.get(normalized)
           if hit is not None:
               self.repo.increment_hit(normalized)
               source_label = f"cache_{hit.source.value}"
               logger.info(
                   "transaction_classifier: cache hit for {!r} → {} (source={})",
                   normalized,
                   hit.category.value,
                   source_label,
               )
               return ClassificationResult(
                   category=hit.category,
                   confidence="high",
                   description_normalized=normalized,
                   source=source_label,  # "cache_llm" or "cache_user_correction"
               )

           result = self.inner.classify(description, few_shot=few_shot)
           if result.source == "llm":
               self.repo.upsert_llm(normalized, result.category)
           # If source == "fallback", do not persist (don't pollute cache with `other`)
           return result
   ```

   **Atenção ao tipo de `ClassificationResult.source`:** feature 29 declara `source: Literal["llm", "fallback"]`. Aqui acrescentamos os 2 novos valores `cache_llm` e `cache_user_correction`. **Atualizar** o `Literal` em `polaris/classification/service.py` para `Literal["llm", "fallback", "cache_llm", "cache_user_correction"]`. Documentar como evolução não-quebrante (caller pode comparar por `result.source.startswith("cache_")`).

2. Estender `polaris/classification/service.py`:
   - Atualizar `Literal` de `ClassificationResult.source` (4 valores)
   - Sem outras mudanças no `TransactionClassifier`

3. Estender `polaris/classification/__init__.py`:
   ```python
   from polaris.classification._cached_classifier import (
       CachedTransactionClassifier,
   )
   from polaris.classification.domain.transaction_category_cache import (
       TransactionCategoryCache,
   )
   from polaris.classification.repository import (
       TransactionCategoryCacheRepository,
   )
   from polaris.classification.mapper import TransactionCategoryCacheMapper
   from polaris.db.enums import CategoryCacheSource

   __all__ += [
       "CachedTransactionClassifier",
       "CategoryCacheSource",
       "TransactionCategoryCache",
       "TransactionCategoryCacheMapper",
       "TransactionCategoryCacheRepository",
   ]
   ```

4. Validar:
   - `pytest tests/integration/classification/test_cached_classifier.py -v` passa
   - `pytest tests/integration/classification` passa
   - `pytest` (suíte completa) passa
   - `ruff check polaris tests` passa

**Convenções obrigatórias:**

- Slice `classification/` agora tem `domain/`, `mapper.py`, `repository.py` (mini-CRUD)
- Domain Python puro
- Repository converte ORM↔entidade via Mapper
- Wrapper não comita; entrypoint comita
- Logs em inglês via `loguru`
- Code em inglês
- Sem `print`

---

## Condição de Conclusão

- Todos os critérios de aceitação do `spec.md` satisfeitos.
- `pytest tests/unit/classification tests/integration/classification` passa.
- `pytest` (suíte completa) passa.
- `ruff check polaris tests` passa.
- Atualizar `.specs/state.md`: `30_classification_cache` → `concluida`.
- Registrar em `.specs/notes.md`:
  - **Slice `classification/` promovida para mini-CRUD** — agora tem `domain/transaction_category_cache.py`, `mapper.py`, `repository.py`. Padrão idêntico ao das slices `expenses/` e `cards/`. Justificativa de promoção: surgiu invariante real (precedência `user_correction > llm`) que justifica regra de domínio na repositório.
  - **`upsert_llm` faz SELECT-then-INSERT/UPDATE explícito** — não usa `on_conflict_do_update` porque a regra de precedência é específica do domínio (refuse overwrite quando `existing.source == user_correction`). Mesmo padrão da feature 22.
  - **`ClassificationResult.source` ganhou 2 valores: `cache_llm` e `cache_user_correction`** — caller pode usar `source.startswith("cache_")` para detectar hit. Não quebra contrato (tipo é `Literal` ampliado, código existente cobre os 2 originais).
  - **Cache não persiste resultados `source=fallback`** — evita contaminar com `other` defaultado quando `StructuredOutputError` ocorre. Re-tentar a classificação na próxima ingestão tem chance maior de sucesso real.
  - **`hit_count` é fire-and-forget** — `increment_hit` em PK inexistente é no-op silencioso. Telemetria leve, não crítica para correctness; não atualiza `updated_at`, para hits não alterarem a ordem de correções recentes usada pelo few-shot.
  - **Empty description short-circuita o cache** — wrapper delega ao inner sem tocar repo. Inner já tem fallback de empty-description (feature 29).
