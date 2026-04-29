# Tasks — Feature 29: transaction_classifier

## Antes de Começar

Leia antes de escrever qualquer linha:

- `.specs/features/29_transaction_classifier/spec.md`
- `.specs/features/28_taxonomy_enum/spec.md` (dep direta — `TransactionCategory`, `category_descriptions`, `coerce_category`)
- `CLAUDE.md`:
  - "DDD incremental — orchestration/adapter slice (`classification/`) só ganha service.py"
  - "LLM — toda chamada passa pelo wrapper"
  - "Pydantic v2 obrigatório"
  - "Defensive programming — não tratar erro de cenário impossível"
- `.specs/prd.md` [§5.2.1 Taxonomia](../../prd.md#521-taxonomia), [§5.2.2 Notas de design](../../prd.md#522-notas-de-design), [§9.7 Correção de classificação](../../prd.md#97-correção-de-classificação--feedback-loop-pro-classificador)
- `.specs/notes.md` — features 18, 19, 20, 21 (padrão `owns_session`, schema permissivo no LLM, validação local, fallback em vez de exception, mock LLM via `respx` strict)
- `polaris/llm/factory.py::get_llm` — assinatura `get_llm(role: str, *, session: Session | None = None) -> RunnableBinding` e callbacks
- `polaris/llm/structured.py::structured_output` — assinatura `structured_output(chat, schema, messages, max_retries=2)`, `StructuredOutputError`
- `polaris/llm/budget.py::BudgetExceededError`
- `polaris/classification/__init__.py` (após feature 28)
- `polaris/classification/taxonomy.py` (já criado — feature 28)
- `polaris/db/enums.py::TransactionCategory` (criado pela feature 28)
- `polaris/ingestion/file_classifier.py` — exemplo de classificador análogo (feature 18); referência de estrutura de prompt + structured_output + fallback

Não ler:

- Specs 30, 31, 32 (consumidoras / paralelas)
- Specs do bloco 1.4 (orquestrador — não toca este classifier diretamente)

---

## Plano de Execução

TDD aplica — há lógica determinística (normalização + construção de prompts) + integração LLM.

- **Grupo 1 — testes** (sequencial, **pausa para aprovação**): unit + integration.
- **Grupo 2 — `_normalization.py` + `_LLMClassifierOutput` + `FewShotExample` + prompts** (paralelo com 3): puros, sem DB, sem LLM.
- **Grupo 3 — `TransactionClassifier` service + integrações** (depende de 2): consome o LLM via wrapper.

---

### Grupo 1 — Testes (um agente)

**Tarefa:** escrever testes — sem implementar.

1. Estrutura:
   - `tests/unit/classification/test_normalization.py`
   - `tests/unit/classification/test_llm_classifier_prompts.py`
   - `tests/integration/classification/test_transaction_classifier.py`

2. Cobertura conforme spec.md "Tests (unit)" e "Tests (integration)".

3. **Mock do LLM** segue padrão das features 18-21:
   - Patchar `polaris.classification.service.structured_output` (ou `polaris.llm.structured.structured_output` — o que estiver no call site real) para retornar `_LLMClassifierOutput` ou levantar `StructuredOutputError`/`BudgetExceededError`
  - Para verificar `llm_usage`, não patchar `structured_output`: esse patch pula `runnable.invoke` e, portanto, os callbacks. Usar chamada LangChain real interceptada por `respx` strict, fixture `integration_db_session`, e depois verificar SELECT em `llm_usage` após classify

4. Para `test_classify_records_llm_usage`, **respx em strict mode** intercepta a chamada — usar a fixture canônica de `tests/integration/conftest.py`.

5. **Parar após criar testes.** Aguardar aprovação.

---

### Grupo 2 — Normalização + Pydantic + prompts (um agente, paralelo com 3, após aprovação)

**Tarefa:** implementar peças puras.

1. `polaris/classification/_normalization.py`:
   ```python
   import re

   _INSTALLMENT_RE = re.compile(r"\s*\d+\s*/\s*\d+\s*")
   _WHITESPACE_RE = re.compile(r"\s+")


   def normalize_description(raw: str | None) -> str:
       if not raw:
           return ""
       text = raw.lower().strip()
       text = _INSTALLMENT_RE.sub(" ", text)
       text = _WHITESPACE_RE.sub(" ", text).strip()
       return text
   ```

2. `polaris/classification/_llm_classifier.py`:
   ```python
   from typing import Literal

   from pydantic import BaseModel, ConfigDict

   from polaris.classification.taxonomy import (
       TransactionCategory,
       category_descriptions,
   )


   class _LLMClassifierOutput(BaseModel):
       model_config = ConfigDict(extra="forbid")

       category: TransactionCategory
       confidence: Literal["low", "medium", "high"]


   class FewShotExample(BaseModel):
       model_config = ConfigDict(frozen=True, extra="forbid")

       description: str
       category: TransactionCategory


   def build_system_prompt() -> str:
       lines = [
           "You are a transaction classifier for a personal finance assistant.",
           "Given a transaction description, classify it into exactly one of the categories below.",
           "",
           "Categories:",
       ]
       for cat, desc in category_descriptions().items():
           lines.append(f"- {cat.value}: {desc}")
       lines += [
           "",
           "Rules:",
           "1. The taxonomy is flat — no subcategories.",
           "2. `debt_and_interest` is reserved for the cost of debt itself "
           "(interest on revolving credit, late fees, bank charges). "
           "Installment purchases are classified by the nature of the purchase, "
           "not by `debt_and_interest`.",
           "3. Mortgage / home financing is classified as `housing` (purpose, not debt).",
           "4. `income` and `investments` may carry positive or negative values "
           "(deposit vs. withdrawal); the category does not change with sign.",
           "5. `other` is a last resort. If you have any reasonable hypothesis, "
           "prefer the closest specific category.",
           "",
           "Confidence:",
           "- `high` — the description is unambiguous (e.g., 'NETFLIX' → subscriptions).",
           "- `medium` — likely category but some ambiguity (e.g., 'PADARIA' could be food or other).",
           "- `low` — genuinely ambiguous; prefer flagging via low confidence rather than guessing.",
           "",
           "Return only the JSON object matching the schema.",
       ]
       return "\n".join(lines)


   def build_human_prompt(
       description_normalized: str,
       *,
       few_shot: list[FewShotExample] | None,
   ) -> str:
       lines = []
       if few_shot:
           lines.append(
               "Examples (real corrections from this user — follow these closely):"
           )
           for ex in few_shot:
               lines.append(f'"{ex.description}" → {ex.category.value}')
           lines.append("")
       lines.append(f"Classify the following: {description_normalized}")
       return "\n".join(lines)
   ```

3. Validar:
   - `pytest tests/unit/classification/test_normalization.py tests/unit/classification/test_llm_classifier_prompts.py -v` passa

---

### Grupo 3 — Service + integração LLM (um agente, depende de 2)

**Tarefa:** implementar `TransactionClassifier` e re-exportar do pacote.

1. `polaris/classification/service.py`:
   ```python
   from dataclasses import dataclass
   from typing import Literal

   from langchain_core.messages import HumanMessage, SystemMessage
   from loguru import logger
   from sqlalchemy.orm import Session

   from polaris.classification._llm_classifier import (
       FewShotExample,
       _LLMClassifierOutput,
       build_human_prompt,
       build_system_prompt,
   )
   from polaris.classification._normalization import normalize_description
   from polaris.classification.taxonomy import TransactionCategory
   from polaris.llm import StructuredOutputError, get_llm, structured_output


   @dataclass(frozen=True)
   class ClassificationResult:
       category: TransactionCategory
       confidence: Literal["low", "medium", "high"]
       description_normalized: str
       source: Literal["llm", "fallback"]


   class TransactionClassifier:
       def __init__(self, session: Session) -> None:
           self.session = session

       def classify(
           self,
           description: str,
           *,
           few_shot: list[FewShotExample] | None = None,
       ) -> ClassificationResult:
           normalized = normalize_description(description)
           if not normalized:
               logger.info(
                   "transaction_classifier: empty description; defaulting to other"
               )
               return ClassificationResult(
                   category=TransactionCategory.other,
                   confidence="low",
                   description_normalized="",
                   source="fallback",
               )

           logger.info(
               "transaction_classifier: classifying {!r} (few_shot={})",
               normalized,
               len(few_shot or []),
           )

           system = build_system_prompt()
           human = build_human_prompt(normalized, few_shot=few_shot)
           messages = [SystemMessage(content=system), HumanMessage(content=human)]

           chat = get_llm("transaction_classifier", session=self.session)
           try:
               output = structured_output(
                   chat, _LLMClassifierOutput, messages, max_retries=2
               )
           except StructuredOutputError as exc:
               logger.warning(
                   "transaction_classifier: schema validation failed after retries; "
                   "falling back to other ({}): {}",
                   normalized,
                   exc,
               )
               return ClassificationResult(
                   category=TransactionCategory.other,
                   confidence="low",
                   description_normalized=normalized,
                   source="fallback",
               )

           logger.info(
               "transaction_classifier: classified {!r} → {} (confidence={}, source=llm)",
               normalized,
               output.category.value,
               output.confidence,
           )
           return ClassificationResult(
               category=output.category,
               confidence=output.confidence,
               description_normalized=normalized,
               source="llm",
           )
   ```

2. Estender `polaris/classification/__init__.py`:
   ```python
   from polaris.classification._llm_classifier import FewShotExample
   from polaris.classification._normalization import normalize_description
   from polaris.classification.service import (
       ClassificationResult,
       TransactionClassifier,
   )
   from polaris.classification.taxonomy import (
       TAXONOMY_VERSION,
       category_descriptions,
       coerce_category,
       is_valid_category,
   )
   from polaris.db.enums import TransactionCategory

   __all__ = [
       "TAXONOMY_VERSION",
       "ClassificationResult",
       "FewShotExample",
       "TransactionCategory",
       "TransactionClassifier",
       "category_descriptions",
       "coerce_category",
       "is_valid_category",
       "normalize_description",
   ]
   ```

3. Validar:
   - `pytest tests/integration/classification/test_transaction_classifier.py -v` passa
   - `pytest` (suíte completa) passa
   - `ruff check polaris tests` passa

**Convenções obrigatórias:**

- Slice `classification/` orchestration/adapter — sem `domain/`
- `_LLMClassifierOutput` Pydantic v2 com `extra="forbid"`
- LLM call via `get_llm` + `structured_output` — nunca provider direto
- `BudgetExceededError` propaga; `StructuredOutputError` vira fallback
- `function_role = "transaction_classifier"` é o role canônico
- Code em inglês
- `loguru` para logs; sem `print`

---

## Condição de Conclusão

- Todos os critérios de aceitação do `spec.md` satisfeitos.
- `pytest tests/unit/classification tests/integration/classification` passa.
- `pytest` (suíte completa) passa.
- `ruff check polaris tests` passa.
- Atualizar `.specs/state.md`: `29_transaction_classifier` → `concluida`.
- Registrar em `.specs/notes.md`:
  - **`function_role = "transaction_classifier"`** registrado como segundo role canônico depois de `"file_classifier"` (feature 18). `llm_usage` agora ganha entradas distinguíveis por etapa do pipeline de ingestão.
  - **`StructuredOutputError` → fallback `(other, low, source="fallback")`** — classifier nunca bloqueia ingestão. Trade-off documentado: diferença vs. feature 18 (que vira `UnknownFileError` e bloqueia upload). Razão: classification é pós-passo recuperável (re-classify depois); ingestion gating não é.
  - **`description_normalized` exportado no resultado** — caller (feature 30) usa como chave de cache; classifier é a única fonte canônica do algoritmo de normalização.
  - **`few_shot: list[FewShotExample] | None` parameterizado já na feature 29** — feature 31 só constrói a lista; não modifica este service. Promove desacoplamento.
  - **Prompt em inglês**, mas descrições de transação podem chegar em pt-BR — LLM moderno lida sem problema. Validado em fixtures de teste com descrições mistas.
