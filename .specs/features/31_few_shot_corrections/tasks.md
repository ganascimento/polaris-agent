# Tasks — Feature 31: few_shot_corrections

## Antes de Começar

Leia antes de escrever qualquer linha:

- `.specs/features/31_few_shot_corrections/spec.md`
- `.specs/features/29_transaction_classifier/spec.md` — `FewShotExample`, `TransactionClassifier.classify(..., few_shot=...)`
- `.specs/features/30_classification_cache/spec.md` — `TransactionCategoryCacheRepository.find_recent_corrections`, `CachedTransactionClassifier`
- `CLAUDE.md`:
  - "Pydantic v2 obrigatório"
  - "Defensive programming — não tratar erro de cenário impossível; validar só em fronteiras"
- `.specs/prd.md` [§5.2.2 Notas de design](../../prd.md#522-notas-de-design)
- `polaris/config/settings.py` (ou onde `Settings` mora) — padrão para adicionar campo
- `polaris/classification/__init__.py` — re-exports atuais
- `polaris/classification/repository.py` — `TransactionCategoryCacheRepository.find_recent_corrections`
- `polaris/classification/_cached_classifier.py` — `CachedTransactionClassifier`

Não ler:

- Spec 32 (paralela, classifier separado)
- Specs do bloco 1.4 (orquestrador)

---

## Plano de Execução

TDD aplica — função pura + wrapper + integração com Settings.

- **Grupo 1 — testes** (sequencial, **pausa para aprovação**): unit + integration.
- **Grupo 2 — `build_few_shot` + `FEW_SHOT_K_DEFAULT` + Settings update** (paralelo com 3): puros + Settings.
- **Grupo 3 — `FewShotEnabledClassifier`** (depende de 2): wrapper.

---

### Grupo 1 — Testes (um agente)

**Tarefa:** escrever testes — sem implementar.

1. Estrutura:
   - `tests/unit/classification/test_few_shot_builder.py`
   - `tests/integration/classification/test_few_shot_classifier.py`

2. Cobertura conforme spec.md "Tests (unit)" e "Tests (integration)". Mockar `CachedTransactionClassifier` via `pytest-mock` em `test_few_shot_classifier.py`.

3. Para `test_few_shot_classifier_calls_build_each_classify`, **não cachear** — adicionar correção entre 2 classifies; segundo deve enxergar a nova.

4. Para tests que dependem de Settings, usar `monkeypatch.setenv("CLASSIFIER_FEW_SHOT_K", "5")` + `get_settings.cache_clear()`. Lembrar que `Settings` exige `TELEGRAM_BOT_TOKEN` e `LLM_API_KEY`; seguir o padrão de `tests/unit/config/test_settings.py` (`set_minimum_required`) e adicionar `CLASSIFIER_FEW_SHOT_K` à lista de envs limpos nesse arquivo.

5. **Parar após criar testes.** Aguardar aprovação.

---

### Grupo 2 — `build_few_shot` + Settings (um agente, paralelo com 3, após aprovação)

**Tarefa:** implementar a função pura e adicionar `classifier_few_shot_k` ao Settings.

1. `polaris/classification/_few_shot.py`:
   ```python
   from polaris.classification._llm_classifier import FewShotExample
   from polaris.classification.repository import (
       TransactionCategoryCacheRepository,
   )


   FEW_SHOT_K_DEFAULT: int = 10


   def build_few_shot(
       repo: TransactionCategoryCacheRepository,
       *,
       k: int = FEW_SHOT_K_DEFAULT,
   ) -> list[FewShotExample]:
       if k < 0:
           raise ValueError(f"k must be >= 0, got {k}")
       if k == 0:
           return []
       entries = repo.find_recent_corrections(limit=k)
       return [
           FewShotExample(
               description=entry.description_normalized,
               category=entry.category,
           )
           for entry in entries
       ]
   ```

2. Estender `polaris/config/settings.py` (ou `polaris/config/__init__.py` — verificar localização real):
   ```python
   from pydantic import Field


   class Settings(BaseSettings):
       # ... campos existentes ...

       classifier_few_shot_k: int = Field(
           default=10,
           ge=0,
           le=50,
           description=(
               "Number of recent user corrections injected as few-shot examples "
               "in the transaction classifier prompt. Default 10; max 50."
           ),
       )
   ```
   Não importar `FEW_SHOT_K_DEFAULT` de `polaris.classification._few_shot` dentro de `settings.py`: isso cria acoplamento `config -> classification` e pode abrir ciclo de import quando a slice crescer. Use o literal `10` aqui e mantenha `FEW_SHOT_K_DEFAULT = 10` em `_few_shot.py`; os testes garantem que os dois permanecem alinhados.

3. Atualizar `.env.example`:
   ```
   # Number of recent user corrections injected as few-shot examples
   # in the transaction classifier prompt. Default 10; max 50.
   CLASSIFIER_FEW_SHOT_K=10
   ```
   Adicionar perto da seção LLM.

4. Re-exportar `FEW_SHOT_K_DEFAULT` e `build_few_shot` em `polaris/classification/__init__.py`.

5. Validar:
   - `pytest tests/unit/classification/test_few_shot_builder.py -v` passa

---

### Grupo 3 — `FewShotEnabledClassifier` (um agente, depende de 2)

**Tarefa:** implementar o wrapper que injeta few-shot.

1. `polaris/classification/_few_shot_classifier.py`:
   ```python
   from sqlalchemy.orm import Session

   from polaris.classification._cached_classifier import (
       CachedTransactionClassifier,
   )
   from polaris.classification._few_shot import (
       build_few_shot,
   )
   from polaris.classification.repository import (
       TransactionCategoryCacheRepository,
   )
   from polaris.classification.service import ClassificationResult
   from polaris.config import get_settings


   class FewShotEnabledClassifier:
       def __init__(
           self,
           session: Session,
           *,
           inner: CachedTransactionClassifier | None = None,
           k: int | None = None,
       ) -> None:
           self.session = session
           self.inner = inner or CachedTransactionClassifier(session)
           self.repo = TransactionCategoryCacheRepository(session)
           self.k = k if k is not None else get_settings().classifier_few_shot_k

       def classify(self, description: str) -> ClassificationResult:
           few_shot = build_few_shot(self.repo, k=self.k)
           return self.inner.classify(description, few_shot=few_shot)
   ```
   Não capturar `ValidationError`/erros de `Settings()` aqui. Configuração inválida (por exemplo `CLASSIFIER_FEW_SHOT_K=-5` ou env obrigatório ausente) deve falhar visivelmente; testes que não querem depender de Settings devem instanciar com `k=` explícito.

2. Estender `polaris/classification/__init__.py`:
   ```python
   from polaris.classification._few_shot import (
       FEW_SHOT_K_DEFAULT,
       build_few_shot,
   )
   from polaris.classification._few_shot_classifier import (
       FewShotEnabledClassifier,
   )

   __all__ += [
       "FEW_SHOT_K_DEFAULT",
       "FewShotEnabledClassifier",
       "build_few_shot",
   ]
   ```

3. Validar:
   - `pytest tests/integration/classification/test_few_shot_classifier.py -v` passa
   - `pytest tests/integration/classification` passa
   - `pytest` (suíte completa) passa
   - `ruff check polaris tests` passa

**Convenções obrigatórias:**

- `build_few_shot` é função pura
- `FewShotEnabledClassifier` segue decorator pattern; `inner` injetável
- Settings via `pydantic-settings` v2 (`Field(default=..., ge=0, le=50)`)
- Code em inglês
- `loguru` se houver logs (poucos esperados aqui — wrapper transparente)
- Sem `print`

---

## Condição de Conclusão

- Todos os critérios de aceitação do `spec.md` satisfeitos.
- `pytest tests/unit/classification tests/integration/classification` passa.
- `pytest` (suíte completa) passa.
- `ruff check polaris tests` passa.
- Atualizar `.specs/state.md`: `31_few_shot_corrections` → `concluida`.
- Registrar em `.specs/notes.md`:
  - **Wrapper triplo do classifier:** `FewShotEnabledClassifier → CachedTransactionClassifier → TransactionClassifier`. Composição via decorator pattern; cada wrapper é opt-in. Caller padrão (parser, tool, orquestrador) usa `FewShotEnabledClassifier`. Testes podem usar nível inferior para isolar comportamento.
  - **Few-shot é construído a cada classify** — não cacheado em memória. Garante propagação imediata de correções entre classifies. Custo: 1 query SELECT extra por classify (índice cobre).
  - **`CLASSIFIER_FEW_SHOT_K`** adicionado ao Settings com `ge=0, le=50`. Default 10 (alinhado com PRD §5.2.2 "K recentes"). `=0` desabilita few-shot sem desinstalar wrapper. `>50` rejeitado para evitar overflow de prompt (~100 chars/exemplo × 50 = 5k chars só de few-shot).
  - **`few_shot=[]` em hit do cache** — wrapper de cache não usa few-shot mas ainda chamamos `build_few_shot`. Otimização possível futura (skip build em hit) descartada por baixo ganho.
  - **Few-shot só de `source=user_correction`** — `source=llm` excluído (PRD §5.2.2: ground truth é só correção do usuário). `repo.find_recent_corrections` já filtra; `build_few_shot` não precisa filtrar de novo.
