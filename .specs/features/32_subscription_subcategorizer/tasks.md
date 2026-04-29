# Tasks — Feature 32: subscription_subcategorizer

## Antes de Começar

Leia antes de escrever qualquer linha:

- `.specs/features/32_subscription_subcategorizer/spec.md`
- `.specs/features/29_transaction_classifier/spec.md` — `TransactionClassifier`, `normalize_description`, `structured_output` pattern
- `.specs/features/28_taxonomy_enum/spec.md` — `TransactionCategory`, `coerce_category` (esta feature não usa diretamente, mas o invariante "subscription_subcategory só faz sense se category=subscriptions" é central)
- `CLAUDE.md`:
  - "DDD incremental — orchestration/adapter slice (`classification/`) cresce com helpers"
  - "Pydantic v2 obrigatório"
  - "LLM via wrapper canônico"
- `.specs/prd.md` [§5.2.1 Taxonomia — subscriptions](../../prd.md#521-taxonomia)
- `.specs/schema.md` — colunas `subscription_subcategory` em `fixed_expense_template` e `credit_card_purchase`
- `.specs/notes.md` — features 18, 19, 20, 21, 29 (padrão schema permissivo Pydantic, fallback em vez de exception, mock LLM via respx)
- `polaris/db/enums.py::SubscriptionSubcategory` — `streaming | gym | saas | news | app_subscription | other`
- `polaris/expenses/repository.py` — `FixedExpenseTemplateRepository` existente (feature 22)
- `polaris/cards/repository.py` — `CreditCardPurchaseRepository` já existe no código atual; falta apenas confirmar/adicionar os métodos necessários (`find_by_id`, `set_subscription_subcategory`)
- `polaris/llm/factory.py::get_llm` e `polaris/llm/structured.py::structured_output`

Não ler:

- Specs do bloco 1.4 (orquestrador — não consome esta feature ainda)

---

## Plano de Execução

TDD aplica — Pydantic schema, prompts puros, service com fallback, helpers de aplicação, e métodos de repositório.

- **Grupo 1 — testes** (sequencial, **pausa para aprovação**): unit + integration.
- **Grupo 2 — Pydantic schema + prompts** (paralelo com 3 e 4): puros.
- **Grupo 3 — `set_subscription_subcategory` em repos** (paralelo com 2 e 4): DB.
- **Grupo 4 — `SubscriptionSubcategorizer` + `apply_*` helpers** (depende de 2 e 3): service.

---

### Grupo 1 — Testes (um agente)

**Tarefa:** escrever testes — sem implementar.

1. Estrutura:
   - `tests/unit/classification/test_subscription_prompts.py`
   - `tests/integration/classification/test_subscription_subcategorizer.py`
   - Possíveis adições em `tests/integration/expenses/` e `tests/integration/cards/` para o método `set_subscription_subcategory` (ou cobrir no `test_subscription_subcategorizer.py` end-to-end).

2. Cobertura conforme spec.md. Para testes de comportamento do service, mockar LLM via patch em `structured_output` no call site (`polaris.classification.subscription`).

3. Para `test_classify_subscription_records_llm_usage`, não patchar `structured_output` (isso pula callbacks). Usar chamada LangChain real interceptada por `respx` strict, fixture `integration_db_session`, e assertion sobre `llm_usage` com `function_role = "subscription_subcategorizer"`.

4. **Parar após criar testes.** Aguardar aprovação.

---

### Grupo 2 — Pydantic schema + prompts (um agente, paralelo com 3 e 4, após aprovação)

**Tarefa:** implementar `_LLMSubscriptionOutput`, `SubscriptionResult`, e os 2 builders de prompt.

1. Definir em `polaris/classification/subscription.py` (a primeira parte do arquivo — service vem no Grupo 4):
   ```python
   from dataclasses import dataclass
   from typing import Literal

   from pydantic import BaseModel, ConfigDict

   from polaris.db.enums import SubscriptionSubcategory


   class _LLMSubscriptionOutput(BaseModel):
       model_config = ConfigDict(extra="forbid")

       is_subscription: bool
       subcategory: SubscriptionSubcategory | None = None
       confidence: Literal["low", "medium", "high"] = "medium"


   @dataclass(frozen=True)
   class SubscriptionResult:
       is_subscription: bool
       subcategory: SubscriptionSubcategory | None
       confidence: Literal["low", "medium", "high"]
       description_normalized: str
       source: Literal["llm", "fallback"]


   def build_subscription_system_prompt() -> str:
       lines = [
           "You determine whether a transaction description is a subscription "
           "and, if so, which subcategory it belongs to.",
           "",
           "Subcategories:",
           "- streaming: Netflix, Spotify, Disney+, HBO, video/music streaming services",
           "- gym: physical or online gym memberships, fitness apps with recurring billing",
           "- saas: SaaS tools (GitHub, Notion, Figma, ChatGPT, productivity software)",
           "- news: newspapers, magazines, news/journalism subscriptions",
           "- app_subscription: mobile app subscriptions not covered by the above "
           "(meditation apps, language apps, niche utilities)",
           "- other: legitimate subscription that does not fit any of the 5 specific buckets "
           "(hobby club, donation that recurs, etc.)",
           "",
           "Rules:",
           "1. If the description is NOT a subscription "
           "(e.g., a one-time grocery purchase miscategorized), set "
           "is_subscription=false and subcategory=null.",
           "2. If you are confident it is a subscription but cannot place it in one of "
           "the 5 specific buckets, use `other`.",
           "3. Confidence: high (unambiguous, e.g., 'NETFLIX'), medium (likely), "
           "low (uncertain).",
           "",
           "Return only the JSON object matching the schema.",
       ]
       return "\n".join(lines)


   def build_subscription_human_prompt(description_normalized: str) -> str:
       return f"Classify the following: {description_normalized}"
   ```

2. Validar:
   - `pytest tests/unit/classification/test_subscription_prompts.py -v` passa

---

### Grupo 3 — `set_subscription_subcategory` em repositories (um agente, paralelo com 2 e 4, após aprovação)

**Tarefa:** adicionar UPDATE direto da coluna em `FixedExpenseTemplateRepository` e em `CreditCardPurchaseRepository`.

1. Estender `polaris/expenses/repository.py`:
   ```python
   from sqlalchemy import update

   from polaris.db.enums import SubscriptionSubcategory
   from polaris.db.models.fixed_expense_template import FixedExpenseTemplateModel


   class FixedExpenseTemplateRepository:
       # ... métodos existentes

       def find_by_id(self, template_id: str) -> FixedExpenseTemplate | None:
           row = self._session.get(FixedExpenseTemplateModel, template_id)
           return FixedExpenseTemplateMapper.to_entity(row) if row else None

       def set_subscription_subcategory(
           self,
           template_id: str,
           subcategory: SubscriptionSubcategory | None,
       ) -> None:
           self._session.execute(
               update(FixedExpenseTemplateModel)
               .where(FixedExpenseTemplateModel.id == template_id)
               .values(subscription_subcategory=subcategory)
           )
           self._session.flush()
   ```

2. Verificar `polaris/cards/repository.py`:
   - `CreditCardPurchaseRepository` já existe no código atual; adicionar `find_by_id` e `set_subscription_subcategory`
   - Se não existe → criar:
   ```python
   class CreditCardPurchaseRepository:
       def __init__(self, session: Session) -> None:
           self._session = session

       def find_by_id(self, purchase_id: str) -> CreditCardPurchase | None:
           row = self._session.get(CreditCardPurchaseModel, purchase_id)
           return CreditCardPurchaseMapper.to_entity(row) if row else None

       def set_subscription_subcategory(
           self,
           purchase_id: str,
           subcategory: SubscriptionSubcategory | None,
       ) -> None:
           self._session.execute(
               update(CreditCardPurchaseModel)
               .where(CreditCardPurchaseModel.id == purchase_id)
               .values(subscription_subcategory=subcategory)
           )
           self._session.flush()
   ```
   Re-exportar no `polaris/cards/__init__.py` se criou novo repo.

3. Validar:
   - Testes específicos do Grupo 1 (`test_repository_set_subscription_subcategory_*`) passam

---

### Grupo 4 — `SubscriptionSubcategorizer` + apply helpers (um agente, depende de 2 e 3)

**Tarefa:** implementar service + helpers.

1. Continuar `polaris/classification/subscription.py`:
   ```python
   from langchain_core.messages import HumanMessage, SystemMessage
   from loguru import logger
   from sqlalchemy.orm import Session

   from polaris.classification._normalization import normalize_description
   from polaris.cards.repository import CreditCardPurchaseRepository
   from polaris.db.enums import SubscriptionSubcategory
   from polaris.expenses.repository import FixedExpenseTemplateRepository
   from polaris.llm import StructuredOutputError, get_llm, structured_output


   class SubscriptionSubcategorizer:
       def __init__(self, session: Session) -> None:
           self.session = session

       def classify_subscription(self, description: str) -> SubscriptionResult:
           normalized = normalize_description(description)
           if not normalized:
               logger.info(
                   "subscription_subcategorizer: empty description; defaulting to "
                   "is_subscription=False"
               )
               return SubscriptionResult(
                   is_subscription=False,
                   subcategory=None,
                   confidence="low",
                   description_normalized="",
                   source="fallback",
               )

           system = build_subscription_system_prompt()
           human = build_subscription_human_prompt(normalized)
           messages = [SystemMessage(content=system), HumanMessage(content=human)]

           chat = get_llm("subscription_subcategorizer", session=self.session)
           try:
               output = structured_output(
                   chat, _LLMSubscriptionOutput, messages, max_retries=2
               )
           except StructuredOutputError as exc:
               logger.warning(
                   "subscription_subcategorizer: schema validation failed for {!r}; "
                   "falling back to is_subscription=False ({})",
                   normalized,
                   exc,
               )
               return SubscriptionResult(
                   is_subscription=False,
                   subcategory=None,
                   confidence="low",
                   description_normalized=normalized,
                   source="fallback",
               )

           # Cross-field consistency:
           # If LLM says NOT a subscription but returns a subcategory, force null.
           # If LLM says IT IS a subscription but doesn't pick a subcategory, coerce to `other`.
           is_sub = output.is_subscription
           subcat = output.subcategory
           if not is_sub:
               subcat = None
           elif subcat is None:
               subcat = SubscriptionSubcategory.other

           logger.info(
               "subscription_subcategorizer: {!r} → is_sub={} subcategory={} "
               "(confidence={}, source=llm)",
               normalized,
               is_sub,
               subcat.value if subcat else None,
               output.confidence,
           )
           return SubscriptionResult(
               is_subscription=is_sub,
               subcategory=subcat,
               confidence=output.confidence,
               description_normalized=normalized,
               source="llm",
           )


   def apply_subscription_subcategory_to_template(
       session: Session,
       *,
       template_id: str,
       description: str | None = None,
   ) -> SubscriptionResult:
       template_repo = FixedExpenseTemplateRepository(session)
       template = template_repo.find_by_id(template_id)  # verificar nome real
       if template is None:
           logger.warning(
               "subscription_subcategorizer: template {} not found; skipping",
               template_id,
           )
           return SubscriptionResult(
               is_subscription=False,
               subcategory=None,
               confidence="low",
               description_normalized="",
               source="fallback",
           )

       if template.category != "subscriptions":
           logger.warning(
               "subscription_subcategorizer: template {} has category={!r} "
               "(not subscriptions); skipping",
               template_id,
               template.category,
           )
           return SubscriptionResult(
               is_subscription=False,
               subcategory=None,
               confidence="low",
               description_normalized="",
               source="fallback",
           )

       desc = description if description is not None else template.description
       result = SubscriptionSubcategorizer(session).classify_subscription(desc)
       if result.is_subscription and result.subcategory is not None:
           template_repo.set_subscription_subcategory(template_id, result.subcategory)
       return result


   def apply_subscription_subcategory_to_purchase(
       session: Session,
       *,
       purchase_id: str,
       description: str | None = None,
   ) -> SubscriptionResult:
       # Análogo. Buscar purchase via CreditCardPurchaseRepository (verificar se existe;
       # senão, fallback para SELECT direto via CreditCardPurchaseModel)
       purchase_repo = CreditCardPurchaseRepository(session)
       purchase = purchase_repo.find_by_id(purchase_id)  # criar se não existe
       if purchase is None:
           logger.warning(
               "subscription_subcategorizer: purchase {} not found; skipping",
               purchase_id,
           )
           return SubscriptionResult(False, None, "low", "", "fallback")

       if purchase.category != "subscriptions":
           logger.warning(
               "subscription_subcategorizer: purchase {} has category={!r} "
               "(not subscriptions); skipping",
               purchase_id,
               purchase.category,
           )
           return SubscriptionResult(False, None, "low", "", "fallback")

       desc = description if description is not None else purchase.description
       result = SubscriptionSubcategorizer(session).classify_subscription(desc)
       if result.is_subscription and result.subcategory is not None:
           purchase_repo.set_subscription_subcategory(purchase_id, result.subcategory)
       return result
   ```
   **Atenção**: verificar nomes reais dos métodos `find_by_id` em `FixedExpenseTemplateRepository` (feature 22) e `CreditCardPurchaseRepository` (feature 23). Se não existirem, adicionar como `def find_by_id(self, id: str) -> Entity | None` no respectivo repo neste grupo (mínima dep).

2. Estender `polaris/classification/__init__.py`:
   ```python
   from polaris.classification.subscription import (
       SubscriptionResult,
       SubscriptionSubcategorizer,
       apply_subscription_subcategory_to_purchase,
       apply_subscription_subcategory_to_template,
   )
   from polaris.db.enums import SubscriptionSubcategory

   __all__ += [
       "SubscriptionResult",
       "SubscriptionSubcategorizer",
       "SubscriptionSubcategory",
       "apply_subscription_subcategory_to_purchase",
       "apply_subscription_subcategory_to_template",
   ]
   ```

3. Validar:
   - `pytest tests/integration/classification/test_subscription_subcategorizer.py -v` passa
   - `pytest tests/integration/classification tests/integration/expenses tests/integration/cards` passa
   - `pytest` (suíte completa) passa
   - `ruff check polaris tests` passa

**Convenções obrigatórias:**

- Slice `classification/` orchestration/adapter (sem `domain/`)
- `_LLMSubscriptionOutput` Pydantic v2 com `extra="forbid"`
- LLM call via `get_llm` + `structured_output`
- `function_role = "subscription_subcategorizer"`
- `BudgetExceededError` propaga; `StructuredOutputError` vira fallback
- Code em inglês; logs em inglês
- Sem `print`

---

## Condição de Conclusão

- Todos os critérios de aceitação do `spec.md` satisfeitos.
- `pytest tests/unit/classification tests/integration/classification tests/integration/expenses tests/integration/cards` passa.
- `pytest` (suíte completa) passa.
- `ruff check polaris tests` passa.
- Atualizar `.specs/state.md`: `32_subscription_subcategorizer` → `concluida`. Bloco 1.3 inteiro fechado.
- Registrar em `.specs/notes.md`:
  - **`function_role = "subscription_subcategorizer"`** registrado como terceiro role canônico (após `"file_classifier"` da feature 18 e `"transaction_classifier"` da feature 29). `llm_usage` agora segrega 3 etapas distintas do pipeline de classificação.
  - **Cross-field consistency forçada no service**: `is_subscription=False` força `subcategory=None`; `is_subscription=True` com `subcategory=None` coerge para `other`. Razão: LLM ocasionalmente devolve estados inconsistentes; service blinda na fronteira.
  - **`apply_subscription_subcategory_to_*` é no-op silencioso quando `category != "subscriptions"`**. Decisão deliberada: subcategoria só faz sentido em assinaturas; chamar com category errada provavelmente é bug do caller (ou re-classificação racing). Log warning + retorna fallback é mais seguro que sobrescrever.
  - **`SubscriptionSubcategorizer` não cacheia** — sem `subscription_subcategory_cache` no schema. Trade-off documentado: subscriptions são fração baixa de transações; custo total é aceitável. Promover a cache se virar gargalo.
  - **Cron de pós-classificação batch fica em backlog** — feature 32 entrega só os componentes; orquestração final (parser → classifier → subcategorizer) é responsabilidade do bloco 1.4 (tools_expenses) ou do scheduler (1.6). Documentar o gap.
