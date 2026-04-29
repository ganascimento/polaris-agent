# Feature 31 — few_shot_corrections

## Objetivo

Entregar o **componente que injeta correções recentes do usuário como few-shot examples no prompt do classificador**. Conforme [PRD §5.2.2 Notas de design](../../prd.md#522-notas-de-design):

> Correção do usuário tem precedência sobre cache de LLM e é injetada como **few-shot** (recentes K correções) no prompt do classificador, pra "ensinar" o modelo entre execuções. Sem fine-tuning no MVP.

A peça é **pequena** mas crítica: sem ela, correções do usuário (feature 34, futura) ficam isoladas no cache; só "ensinam" o modelo via lookup quando a descrição **exata** repete. Com ela, descrições **semanticamente parecidas** se beneficiam do sinal — e.g., usuário corrige "Uber Trip" para `transport`; próximo "Uber Pool" também tende a ser `transport` porque o LLM vê o exemplo no prompt.

A feature entrega:

1. **`build_few_shot(repo, *, k=DEFAULT_K) -> list[FewShotExample]`** — função pura que consulta o repositório (feature 30) e retorna a lista no formato esperado pelo `TransactionClassifier.classify(few_shot=...)` (feature 29). Constante `FEW_SHOT_K_DEFAULT = 10`; o default efetivo do wrapper é configurável via env (`CLASSIFIER_FEW_SHOT_K`, default 10) — ajustável sem deploy quando decidirmos calibrar.
2. **Wrapper `FewShotEnabledClassifier`** — decora `CachedTransactionClassifier` (feature 30): chama `build_few_shot(repo)` antes de invocar `classify` e injeta a lista. Resultado: caller (parser, tool, orquestrador) usa **um único entrypoint** (`FewShotEnabledClassifier.classify(description)`) sem se preocupar com cache nem few-shot. Wrappers em camadas seguindo decorator pattern: `FewShotEnabled → Cached → Transaction (LLM)`.
3. **Política de seleção dos K**: `repo.find_recent_corrections(limit=K)` (feature 30) ordenado `updated_at DESC`. Sem deduplicação por categoria (descrições distintas podem mapear pra mesma categoria — sinal útil), sem balanceamento de categorias (PRD não pede; correções recentes são canônicas).
4. **Empty/missing handling**: 0 correções no DB → `few_shot=[]` → prompt humano sem bloco "Examples" (feature 29 já trata). Cache vazio é o estado bootstrap; classifier roda sem perda de função.

A feature **não modifica** os classifiers das features 29 ou 30 — entrega um **terceiro wrapper**. Justificativa: cada wrapper tem uma responsabilidade clara (cache vs. few-shot), e a feature 31 é opt-in (caller escolhe usar `FewShotEnabledClassifier` ou `CachedTransactionClassifier` sem few-shot). Em runtime, o orquestrador sempre vai querer few-shot habilitado; mas testes unitários ficam mais limpos podendo escolher o nível.

A feature **não persiste** novas correções (feature 30 entrega `repo.upsert_user_correction` e a feature 34 chama). **Não modifica o cache** — é puro leitor. **Não invoca o LLM diretamente** — delega ao inner classifier.

Conforme PRD §5.2.2, **few-shot é só `source=user_correction`** (não `source=llm`); razão: classificações `llm` no cache podem estar erradas (foi a primeira chance do modelo, sem sinal humano), enquanto `user_correction` é ground truth.

Destrava: integração final de classificação no caminho de ingestão (futuro próximo, fora do escopo do bloco 1.3). Quando feature 34 expor `correct_transaction_category`, cada correção naturalmente alimenta o few-shot da próxima invocação.

---

## Referência nos Specs

- CLAUDE.md: "Decorator pattern via wrappers"; "Pydantic v2 obrigatório"; "Settings (BaseSettings)" — `CLASSIFIER_FEW_SHOT_K`
- prd.md: [§5.2.2 Notas de design](../../prd.md#522-notas-de-design) — fonte primária do comportamento few-shot; [§9.7 Correção de classificação](../../prd.md#97-correção-de-classificação--feedback-loop-pro-classificador) — onde `user_correction` nasce
- schema.md: [`transaction_category_cache`](../../schema.md#transaction_category_cache) — `source = user_correction` é a fonte do few-shot
- tools.md: [§6.1 grupo `expenses`](../../tools.md#61-grupo-expenses) — `correct_transaction_category` (feature 34) gera correções; few-shot consome
- use_cases.md: §4 ("Few-shot a partir das últimas K correções injetadas no prompt do classificador")

---

## Arquivos Envolvidos

**Criar:**

- `polaris/classification/_few_shot.py`:
  - `FEW_SHOT_K_DEFAULT: int = 10` — constante exportada
  - `def build_few_shot(repo: TransactionCategoryCacheRepository, *, k: int = FEW_SHOT_K_DEFAULT) -> list[FewShotExample]`:
    - Validação: `k >= 0`; `k == 0` → `[]` direto sem query
    - `entries = repo.find_recent_corrections(limit=k)`
    - Mapeia para `FewShotExample(description=entry.description_normalized, category=entry.category)` preservando ordem (mais recente primeiro)
    - **Determinístico**: mesma DB → mesma lista
- `polaris/classification/_few_shot_classifier.py`:
  - `class FewShotEnabledClassifier`:
    - `def __init__(self, session: Session, *, inner: CachedTransactionClassifier | None = None, k: int | None = None) -> None`
    - `inner` default `CachedTransactionClassifier(session)`
    - `k` default lê de `get_settings().classifier_few_shot_k` (que default `FEW_SHOT_K_DEFAULT`)
    - `repo = TransactionCategoryCacheRepository(session)` — para `build_few_shot`
    - `def classify(self, description: str) -> ClassificationResult`:
      1. `few_shot = build_few_shot(self.repo, k=self.k)`
      2. `return self.inner.classify(description, few_shot=few_shot)`
    - **Atenção:** few-shot é **construído a cada classify** — não cacheia em memória. Razão: correções podem ser adicionadas entre chamadas (especialmente em sessões de "correção em lote" pelo usuário). Custo: 1 query SELECT por classify; aceitável (índice de `(source, updated_at)` cobre)
- `polaris/classification/__init__.py` (estender) — re-exporta `FewShotEnabledClassifier`, `build_few_shot`, `FEW_SHOT_K_DEFAULT`
- `tests/unit/classification/test_few_shot_builder.py`
- `tests/integration/classification/test_few_shot_classifier.py`

**Modificar:**

- `polaris/config/settings.py` (ou onde `Settings` mora):
  - Adicionar `classifier_few_shot_k: int = Field(default=FEW_SHOT_K_DEFAULT, ge=0, le=50)` — env `CLASSIFIER_FEW_SHOT_K`
  - Default 10; cap superior 50 para evitar prompt overflow se usuário configurar valor absurdo
- `.env.example` — adicionar:
  ```
  # Number of recent user corrections injected as few-shot examples
  # in the transaction classifier prompt. Default 10; max 50.
  CLASSIFIER_FEW_SHOT_K=10
  ```

---

## Critérios de Aceitação

**`build_few_shot`**

- [ ] `build_few_shot(repo, k=0)` → `[]` (sem query)
- [ ] `build_few_shot(repo, k=10)` em DB com 0 correções → `[]`
- [ ] `build_few_shot(repo, k=10)` em DB com 3 correções → lista com 3 `FewShotExample`
- [ ] `build_few_shot(repo, k=10)` em DB com 15 correções → lista com 10, mais recentes primeiro
- [ ] Cada elemento tem `description = entry.description_normalized` (não bruta) e `category = entry.category` (`TransactionCategory` enum)
- [ ] **Não inclui** entries com `source = llm` — só `user_correction`
- [ ] Ordem: `updated_at DESC` (preservada do repo)
- [ ] `k < 0` → `ValueError("k must be >= 0")`
- [ ] **Função pura** quanto à entrada (`repo`, `k`); a única fonte de não-determinismo é o estado do DB

**`FewShotEnabledClassifier`**

- [ ] `classify(description)` chama `build_few_shot(repo, k=self.k)` antes de invocar `inner.classify`
- [ ] Lista construída é passada como `few_shot=` para `inner.classify`
- [ ] `k` resolve via construtor → `Settings.classifier_few_shot_k` → `FEW_SHOT_K_DEFAULT` (cascata)
- [ ] Construtor com `k=5` → `build_few_shot(..., k=5)` na call
- [ ] Construtor sem `k` mas `Settings.classifier_few_shot_k=15` → `build_few_shot(..., k=15)`
- [ ] Construtor sem `k` e Settings `=10` (default) → `build_few_shot(..., k=10)`
- [ ] **DB vazio** (0 correções) → `inner.classify(..., few_shot=[])` — lista vazia, prompt humano sem bloco "Examples" (feature 29 já trata; verificar via spy do prompt)
- [ ] **Pré-popular 3 correções** + classify nova descrição → inner recebe `few_shot` com os 3 exemplos
- [ ] `BudgetExceededError` propaga (do inner)
- [ ] `ClassificationResult` retornada **sem alteração** — wrapper só prepara few-shot, não modifica resultado
- [ ] Hit no cache (sem chamar LLM) → wrapper de cache não usa `few_shot`; **build_few_shot ainda é chamado** (custo 1 query irrelevante)
  - **Nota de design:** poderíamos otimizar pulando `build_few_shot` em hit, mas isso requer reorder dos wrappers ou flag de "skip few-shot if cache hits". Não compensa o ganho marginal; mantemos a simplicidade
- [ ] Wrapper expõe `inner` (testes inspecionam) e `repo` (não obrigatório, mas conveniente para testes que verificam side-effects)

**Settings**

- [ ] `Settings` carrega `classifier_few_shot_k` do env `CLASSIFIER_FEW_SHOT_K`
- [ ] Default `10`
- [ ] `CLASSIFIER_FEW_SHOT_K=0` → 0 (válido, desabilita few-shot)
- [ ] `CLASSIFIER_FEW_SHOT_K=-5` → `ValidationError` (Pydantic `ge=0`)
- [ ] `CLASSIFIER_FEW_SHOT_K=100` → `ValidationError` (`le=50`)
- [ ] `.env.example` atualizado

**Tests (unit — `test_few_shot_builder.py`)**

- [ ] `test_build_few_shot_with_k_zero_returns_empty`
- [ ] `test_build_few_shot_negative_k_raises`
- [ ] `test_build_few_shot_maps_entries_to_examples` — mock `repo.find_recent_corrections` retornando 3 `TransactionCategoryCache`; assert lista de 3 `FewShotExample` com fields corretos
- [ ] `test_build_few_shot_preserves_order` — repo retorna `[B, A, C]` → lista é `[B, A, C]`
- [ ] `test_build_few_shot_passes_k_to_repo` — mock spy em `find_recent_corrections`; assert chamado com `limit=K`

**Tests (integration — `test_few_shot_classifier.py`)**

- [ ] `test_few_shot_classifier_uses_default_k_from_settings` — Settings default; classify; assert inner recebeu `few_shot=[]` (DB vazio)
- [ ] `test_few_shot_classifier_uses_explicit_k` — construtor `k=5`; pré-popular 10 correções; classify → inner recebe lista com 5 (não 10)
- [ ] `test_few_shot_classifier_passes_examples_to_inner` — pré-popular 3 correções de categorias diferentes; classify; assert inner.classify chamado com `few_shot` contendo as 3
- [ ] `test_few_shot_classifier_excludes_llm_source` — pré-popular 3 com `source=llm` + 2 com `source=user_correction`; classify → inner recebe 2 (apenas user_correction)
- [ ] `test_few_shot_classifier_recent_first` — pré-popular 3 correções com `updated_at` espaçados; classify → inner recebe lista ordenada DESC
- [ ] `test_few_shot_classifier_propagates_result` — inner mockado retorna `ClassificationResult(food, high, "x", "llm")`; wrapper retorna idem (sem modificação)
- [ ] `test_few_shot_classifier_propagates_budget_exceeded`
- [ ] `test_few_shot_classifier_does_not_persist` — fixture session; classify; rollback → 0 changes em cache (wrapper só lê do repo)
- [ ] `test_few_shot_classifier_calls_build_each_classify` — 2 classifies consecutivos com correções adicionadas entre eles → segundo classify usa lista atualizada (não cache em memória)
- [ ] `pytest tests/unit/classification tests/integration/classification` passa
- [ ] `ruff check polaris tests` passa

**Convenções**

- [ ] `build_few_shot` é função pura (recebe repo + k; sem side effects além das queries do repo)
- [ ] `FewShotEnabledClassifier` segue decorator pattern — `inner` injetável
- [ ] Settings via `pydantic-settings` v2 (`Field(default=..., ge=0, le=50)`)
- [ ] Code em inglês
- [ ] Logs em inglês (loguru)
- [ ] Sem `print`

---

## Fora do Escopo

- **Modificação dos classifiers das features 29/30** — fora; entregamos um terceiro wrapper.
- **Persistência de correções** — feature [`30_classification_cache`](../30_classification_cache/spec.md) (`upsert_user_correction`).
- **Tool `correct_transaction_category`** — feature [`34_tools_expenses`](../../state.md). Esta tool gera correções; few-shot consome no próximo classify.
- **Balanceamento de classes** (garantir variedade de categorias no few-shot) — fora; PRD pede "K mais recentes", e não há evidência ainda de que diversidade ajude. Adicionável em iteração futura como `build_balanced_few_shot`.
- **Cache em memória do few-shot** — fora; rebuild a cada classify mantém atualização imediata e simplicidade.
- **Few-shot com source=llm** — fora; PRD §5.2.2 explicita que few-shot vem de `user_correction` (ground truth).
- **Pesos / ranking dos exemplos** (correções mais frequentes vs. mais recentes) — fora; ordem temporal é suficiente.
- **Ajuste do prompt para variar quando há 0 correções** — fora; `build_human_prompt` (feature 29) já omite o bloco "Examples" quando lista está vazia.
- **Métricas de hit-rate de few-shot** (quantos classifies usaram exemplos) — fora; CLI `polaris stats` evolui conforme demanda.
- **Refresh on-demand pelo bot** ("limpa few-shot" / "esquece correções recentes") — fora; cache cresce monotonicamente; manutenção via DB direto se necessário.
- **Localização dos exemplos** — exemplos preservam descrição original (que pode estar em pt-BR); LLM lida com bilingue. Sem tradução pré-prompt.
