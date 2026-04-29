# Feature 29 — transaction_classifier

## Objetivo

Entregar o **classificador de transações por LLM com structured output** — dado uma descrição (linha de extrato, item de fatura, gasto fixo da planilha), devolve um `TransactionCategory` (feature 28). Esta é a peça central do bloco 1.3: parsers (features 19/22/23/24) hoje gravam `category="other"` placeholder; a partir desta feature, eles podem (futuro próximo) chamar `classify_transaction(description)` antes de persistir, ou o classificador roda em batch sobre rows com `category="other"`. Sem classificador, todas as transações ficam em `"other"` indefinidamente — agregadores quebram, alertas de "categoria acima da média" não funcionam, e o juiz determinístico do debate fica cego em `spending_patterns`.

A feature é uma **slice orchestration/adapter** em `polaris/classification/`. Não tem regra de negócio cross-entidade própria, persistência própria (cache é feature 30), nem entrypoint próprio (cron job, handler do bot, ou tool são consumidores que ainda não existem). Layout segue CLAUDE.md "DDD incremental — orchestration/adapter slice (`classification/`) só ganha service.py":

```
polaris/classification/
├── taxonomy.py          # feature 28 (já criado)
├── service.py           # TransactionClassifier (esta feature)
├── _normalization.py    # normalize_description() — usado também pela feature 30
├── _llm_classifier.py   # _LLMClassifierOutput Pydantic + prompt + structured_output call
└── __init__.py
```

Conforme [PRD §5.2.1 Taxonomia](../../prd.md#521-taxonomia) e [§5.2.2 Notas de design](../../prd.md#522-notas-de-design):

- Input: `description: str` (descrição **bruta** vinda do parser; classifier normaliza internamente para o prompt e expõe `description_normalized` no resultado para a feature 30 cachear)
- Output: `ClassificationResult(category: TransactionCategory, confidence: Literal["low", "medium", "high"], description_normalized: str, source: Literal["llm", "fallback"])`
- LLM call via `get_llm("transaction_classifier", session=session)` + `structured_output(...)` (feature 14, 2 retries embutidos)
- Failure modes:
  - `BudgetExceededError` → propaga (caller decide UX)
  - `StructuredOutputError` (após 2 retries do helper) → fallback `category=other, confidence=low, source="fallback"`, log `WARNING`. Razão: classifier não pode bloquear ingestão; "other" é deliberado como degradação aceitável (PRD §5.2.2 "`other` deve ser raro" é orientação; falha de schema é caso de fallback aceitável)
  - LLM retornando categoria fora da taxonomia → impossível por design (`structured_output` valida `_LLMClassifierOutput` que tipa `category: TransactionCategory`); se acontecer (validação pós-Pydantic falhar) → mesmo fallback de `StructuredOutputError`

A feature **não** consulta cache (feature 30 entrega o wrapper que consulta cache antes de chamar este classifier — invertendo: cache é caller, classifier é callee). **Não** injeta few-shot (feature 31 injeta antes de invocar este classifier — a função aceita `few_shot: list[FewShotExample] | None = None` parameterizado, default `None`). **Não** classifica subscription_subcategory (feature 32 entrega classifier separado).

Destrava: feature 30 (cache wrapper consome este classifier), feature 31 (modifica este prompt para injetar few-shot), feature 32 (segue padrão), e features 19/22/23/24 ganham um pós-passo opcional (não obrigatório nesta feature) que classifica transações com `category="other"` — dispatch desse pós-passo fica em backlog do bloco 1.4 (`tools_expenses` quando expor `correct_transaction_category` e re-classificação manual).

---

## Referência nos Specs

- CLAUDE.md: "DDD incremental — orchestration/adapter slice (`classification/`) só cria `service.py` quando houver regra cross-entidade real"; "Stack — LLM client LangChain + LangGraph"; "Convenções de código — LLM (sempre via wrapper)"; "Pydantic v2 obrigatório"
- prd.md: [§5.2.1 Taxonomia](../../prd.md#521-taxonomia), [§5.2.2 Notas de design](../../prd.md#522-notas-de-design) — fonte primária; `flat`, `debt_and_interest ≠ parcelamentos`, `income`/`investments` carregam sinal, `other` raro
- prd.md: [§9.7 Correção de classificação](../../prd.md#97-correção-de-classificação--feedback-loop-pro-classificador) — o feedback loop usa este classificador em ingestões futuras
- schema.md: [`transaction_category_cache`](../../schema.md#transaction_category_cache) — esta feature **não** persiste, mas o `description_normalized` que ela emite é a chave do cache (feature 30)
- schema.md: [`llm_usage`](../../schema.md#llm_usage) — `function_role = "transaction_classifier"` é o role canônico (segue padrão de feature 18: `"file_classifier"`)
- tools.md: [§6.1 grupo `expenses`](../../tools.md#61-grupo-expenses) — `correct_transaction_category` (feature 34) usará este classificador indiretamente quando o usuário pedir reclassificação automática; cobertura imediata é manual (input direto de categoria)
- use_cases.md: §4 ("Classificação de transação por LLM com structured output"; "Categoria ambígua → pergunta no chat" — esta feature **não** pergunta no chat; retorna `confidence="low"`; orquestrador (bloco 1.4) decide perguntar)

---

## Arquivos Envolvidos

**Criar:**

- `polaris/classification/_normalization.py`:
  - `_INSTALLMENT_RE = re.compile(r"\s*\d+\s*/\s*\d+\s*")` — captura `3/12`, `03 / 12`, etc.
  - `def normalize_description(raw: str) -> str` — `raw.lower().strip()`; remove tokens de parcela (`re.sub(_INSTALLMENT_RE, " ", ...)`); colapsa whitespace múltiplo; retorna string vazia se input vazio/None. Determinístico, puro, sem I/O. Compartilhado com feature 30
- `polaris/classification/_llm_classifier.py`:
  - `class _LLMClassifierOutput(BaseModel)`:
    - `category: TransactionCategory` (Pydantic v2 valida automaticamente contra o enum)
    - `confidence: Literal["low", "medium", "high"]`
    - `model_config = ConfigDict(extra="forbid")` — rejeita campos extras do LLM
  - `class FewShotExample(BaseModel)`:
    - `description: str`
    - `category: TransactionCategory`
    - Frozen via `model_config = ConfigDict(frozen=True)` (value object)
  - `def build_system_prompt() -> str` — constrói prompt em inglês:
    - Lista a taxonomia com descrições (consome `category_descriptions()` da feature 28)
    - Inclui regras de [PRD §5.2.2](../../prd.md#522-notas-de-design): `flat`, `debt_and_interest` é só juros/encargos (não parcelamentos), `housing` cobre financiamento imobiliário, `income`/`investments` carregam sinal, `other` deve ser último recurso
    - Pede que o modelo retorne `category` da taxonomia + `confidence` (`low` quando ambíguo, `medium` quando provável, `high` quando inequívoco)
  - `def build_human_prompt(description_normalized: str, *, few_shot: list[FewShotExample] | None) -> str`:
    - Se `few_shot` não vazio (lista com 1+ exemplos): inclui bloco "Examples (real corrections from this user — follow these closely):" com 1 exemplo por linha (`"<description>" → <category>`)
    - Inclui instrução final "Classify the following: <description_normalized>"
- `polaris/classification/service.py`:
  - `@dataclass(frozen=True) class ClassificationResult`:
    - `category: TransactionCategory`
    - `confidence: Literal["low", "medium", "high"]`
    - `description_normalized: str`
    - `source: Literal["llm", "fallback"]`
  - `class TransactionClassifier`:
    - `def __init__(self, session: Session) -> None`
    - `def classify(self, description: str, *, few_shot: list[FewShotExample] | None = None) -> ClassificationResult`
    - Método chama `normalize_description(description)`, monta prompts, invoca `structured_output(get_llm("transaction_classifier", session=self.session), _LLMClassifierOutput, messages, max_retries=2)`. Em sucesso, retorna `ClassificationResult(category=output.category, confidence=output.confidence, description_normalized=normalized, source="llm")`. Em `StructuredOutputError`, retorna fallback `(other, low, normalized, "fallback")` com log `WARNING`
- `polaris/classification/__init__.py` (estender):
  - Re-exporta `TransactionClassifier`, `ClassificationResult`, `FewShotExample`, `normalize_description`
- `tests/unit/classification/test_normalization.py`
- `tests/unit/classification/test_llm_classifier_prompts.py` — testa `build_system_prompt` e `build_human_prompt` (puros)
- `tests/integration/classification/test_transaction_classifier.py`

**Modificar:**

- `polaris/llm/factory.py` — não muda; `get_llm("transaction_classifier", session=...)` já é roteado pelo wrapper canônico (feature 10/12/13). O `function_role` "transaction_classifier" passa pelo callback de `llm_usage` automaticamente

---

## Critérios de Aceitação

**`normalize_description` (puro)**

- [ ] `normalize_description("Uber Trip 3/12")` → `"uber trip"`
- [ ] `normalize_description("UBER TRIP")` → `"uber trip"`
- [ ] `normalize_description("  Uber  Trip  ")` → `"uber trip"` (collapse de whitespace múltiplo)
- [ ] `normalize_description("Compra parcelada 03/12")` → `"compra parcelada"`
- [ ] `normalize_description("Pagamento 1/1")` → `"pagamento"` (parcela única também é stripada)
- [ ] `normalize_description("Aluguel apto")` → `"aluguel apto"` (sem alteração além de lowercase/trim)
- [ ] `normalize_description("Netflix.com 8/12 - assinatura")` → `"netflix.com - assinatura"` (preserva resto)
- [ ] `normalize_description("")` → `""`
- [ ] `normalize_description("   ")` → `""`
- [ ] `normalize_description("3/12")` → `""` (input só com marcador → vazio)
- [ ] Determinístico: 2 chamadas com mesmo input retornam exatamente a mesma string
- [ ] Função pura: `import polaris.classification._normalization` não toca DB, LLM, file system

**`_LLMClassifierOutput` (Pydantic v2)**

- [ ] Aceita `{"category": "housing", "confidence": "high"}` → `TransactionCategory.housing`
- [ ] Rejeita `category="HOUSING"` (case-sensitive — alinhado com `is_valid_category`)
- [ ] Rejeita `category="housing", confidence="VERY_HIGH"` (Literal mismatch)
- [ ] Rejeita campo extra `{"category": "housing", "confidence": "high", "explanation": "..."}` (`extra="forbid"`)
- [ ] Rejeita `category=null`
- [ ] Rejeita estrutura sem `confidence`
- [ ] `model_validate({...}).category == TransactionCategory.housing`

**`FewShotExample`**

- [ ] Frozen — `example.description = "x"` → `ValidationError`
- [ ] Aceita `description: str`, `category: TransactionCategory`
- [ ] Rejeita `category` fora da taxonomia (Pydantic valida enum)

**Prompts**

- [ ] `build_system_prompt()` é determinístico (sem `datetime.now()`/random)
- [ ] Inclui exatamente os 11 valores da taxonomia (assert via grep dos 11 nomes no output)
- [ ] Inclui as descrições de `category_descriptions()` (assert presença substring "rent, mortgage" para `housing`)
- [ ] Inclui as 4 regras críticas de §5.2.2: `flat`, `debt_and_interest` não cobre parcelamentos, `housing` cobre financiamento imobiliário, `other` é último recurso (verificar substrings característicos)
- [ ] Texto **em inglês** (assert ausência de palavras em pt-BR óbvias como "categoria", "deve")
- [ ] `build_human_prompt(description_normalized="aluguel apto", few_shot=None)` inclui exatamente a string `"aluguel apto"` (description_normalized) e instrução de classificação
- [ ] `build_human_prompt(..., few_shot=[ex1, ex2])` inclui bloco "Examples" com 2 linhas no formato `"<description>" → <category>`; ordem preserva a lista
- [ ] `build_human_prompt(..., few_shot=[])` (lista vazia) → não inclui bloco "Examples" (mesmo comportamento de `None`)

**`TransactionClassifier.classify`**

- [ ] Caso feliz: descrição → `ClassificationResult(category=<da resposta>, confidence=<da resposta>, description_normalized=<normalizada>, source="llm")`
- [ ] `description_normalized` no resultado é exatamente o output de `normalize_description(description)` — caller usa esse valor como chave de cache (feature 30)
- [ ] Quando `few_shot=None` ou `few_shot=[]`, prompt humano não inclui bloco de examples
- [ ] Quando `few_shot` tem N≥1 elementos, prompt humano inclui bloco de examples
- [ ] LLM call via `get_llm("transaction_classifier", session=self.session)` — `function_role` aparece em `llm_usage`
- [ ] `structured_output(..., max_retries=2)` — alinhado com feature 14
- [ ] `StructuredOutputError` → fallback `ClassificationResult(category=other, confidence=low, description_normalized=<norm>, source="fallback")`; log `warning("transaction_classifier: schema validation failed after retries; falling back to other ({})", description_normalized)`. **Não levanta**
- [ ] `BudgetExceededError` propaga sem captura — caller (orchestrator) decide UX
- [ ] Outras exceções (rede, validação inesperada) propagam sem captura — não mascarar bugs
- [ ] Quando descrição vazia (`normalize_description` devolve `""`) → **não chama LLM**; retorna `ClassificationResult(other, low, "", "fallback")` com log `info("transaction_classifier: empty description; defaulting to other")`
- [ ] Logs em inglês via `loguru`:
  - `info("transaction_classifier: classifying {!r} (few_shot={})", description_normalized, len(few_shot or []))` antes da call
  - `info("transaction_classifier: classified {!r} → {} (confidence={}, source=llm)", description_normalized, category.value, confidence)` em sucesso
  - `warning(...)` no fallback

**Tests (unit)**

- [ ] `test_normalize_description_lowercases`
- [ ] `test_normalize_description_strips_installment_markers`
- [ ] `test_normalize_description_collapses_whitespace`
- [ ] `test_normalize_description_handles_only_marker_input`
- [ ] `test_normalize_description_handles_empty_and_whitespace`
- [ ] `test_normalize_description_idempotent` — `normalize(normalize(x)) == normalize(x)`
- [ ] `test_llm_classifier_output_validates_taxonomy`
- [ ] `test_llm_classifier_output_rejects_extra_fields`
- [ ] `test_few_shot_example_is_frozen`
- [ ] `test_build_system_prompt_includes_all_11_categories`
- [ ] `test_build_system_prompt_includes_design_rules`
- [ ] `test_build_human_prompt_with_few_shot`
- [ ] `test_build_human_prompt_without_few_shot`
- [ ] `test_build_human_prompt_with_empty_few_shot_omits_block`

**Tests (integration)**

- [ ] `test_classify_happy_path` — mock `structured_output` retornando `_LLMClassifierOutput(category=housing, confidence=high)` → result.category == housing, result.source == "llm", `description_normalized` aplicado
- [ ] `test_classify_normalizes_description_in_result` — input `"Uber Trip 3/12"` → `result.description_normalized == "uber trip"`
- [ ] `test_classify_few_shot_passed_to_prompt` — mock spy do prompt; verifica que linhas de exemplo aparecem
- [ ] `test_classify_no_few_shot_omits_block` — sem few-shot → prompt humano não tem "Examples"
- [ ] `test_classify_structured_output_error_falls_back_to_other` — mock levanta `StructuredOutputError` → result.category == other, result.confidence == low, result.source == "fallback"; **sem exception**
- [ ] `test_classify_budget_exceeded_propagates` — mock levanta `BudgetExceededError` → `with pytest.raises(BudgetExceededError):`
- [ ] `test_classify_empty_description_skips_llm` — descrição `""` → result com source="fallback", **runnable.invoke nunca chamado**
- [ ] `test_classify_records_llm_usage` — usar uma chamada LangChain real interceptada por `respx` strict (não patchar `structured_output`, pois isso pula callbacks); após `classify`, query `llm_usage` retorna ≥1 row com `function_role = "transaction_classifier"` (provada pelo callback de feature 12)
- [ ] `test_classify_uses_taxonomy_enum_in_prompt` — mock spy do system prompt; assert que cada um dos 11 valores aparece como substring
- [ ] `test_classify_with_real_taxonomy_descriptions` — system prompt inclui descrições de `category_descriptions()`
- [ ] `pytest tests/unit/classification tests/integration/classification` passa
- [ ] `ruff check polaris tests` passa

**Convenções**

- [ ] Slice `polaris/classification/` é orchestration/adapter — sem `domain/` (decisão CLAUDE.md "DDD incremental")
- [ ] `_LLMClassifierOutput` é Pydantic v2 (`BaseModel`, `ConfigDict(extra="forbid")`)
- [ ] `ClassificationResult` é dataclass frozen (value object — sem regra de negócio)
- [ ] LLM call via `get_llm` + `structured_output` — nunca provider direto
- [ ] Sem `print`; só `loguru`
- [ ] Logs em inglês; **não logar** descrição bruta com PII potencial — apenas `description_normalized` (já lowercase/trim, sem marcadores; PII residual em descrições de transação aceitável já que usuário escolheu compartilhar — alinhado com filtro de redação de feature 05)
- [ ] Code em inglês

---

## Fora do Escopo

- **Cache de classificação** — feature [`30_classification_cache`](../30_classification_cache/spec.md). Esta feature **não consulta nem persiste cache**. A feature 30 entrega um wrapper (`CachedTransactionClassifier`) que faz cache lookup → fallback para este classifier → grava cache.
- **Few-shot a partir de correções do usuário** — feature [`31_few_shot_corrections`](../31_few_shot_corrections/spec.md). Esta feature **aceita** `few_shot: list[FewShotExample] | None` parameterizado; a feature 31 entrega o componente que **constrói** essa lista a partir de `transaction_category_cache` com `source=user_correction`.
- **Subscription subcategorizer** — feature [`32_subscription_subcategorizer`](../32_subscription_subcategorizer/spec.md). Classifier separado; pode ser invocado sequencialmente após este (quando `category == "subscriptions"`) — orquestração fica na feature 32.
- **Re-classificação em batch** de rows com `category="other"` — fora; feature futura no bloco 1.4 ou 1.6 (cron job).
- **Pergunta no chat para `confidence=low`** — fora; orquestrador (bloco 1.4 — features 33/34) consome o resultado e decide perguntar; classifier só reporta confidence.
- **Rate limit / debounce** — fora; budget gate (feature 13) já protege contra runaway.
- **Tradução de descrição pra inglês antes do LLM** — fora; LLMs modernos lidam com pt-BR direto. Prompts em inglês para consistência (PRD não pede pt-BR no LLM internamente).
- **Persistência de `description_normalized` em `bank_transaction`/`credit_card_invoice_line`** — fora; campo é só output em runtime; cache (feature 30) usa como PK.
- **`source_type` discriminator** (qual tabela a transação veio) — fora; classifier opera sobre `description: str`, agnóstico de origem. Caller (parser ou tool) sabe a origem.
- **Logging do prompt completo** — fora; system prompt é estático e cabe em snapshot de teste; runtime loga apenas `description_normalized` + resultado.
- **Aprendizado online / fine-tuning** — fora; PRD §5.2.2 explicita "Sem fine-tuning no MVP". Few-shot via correções é o substituto.
