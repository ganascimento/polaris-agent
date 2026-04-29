# Feature 32 — subscription_subcategorizer

## Objetivo

Entregar o **subcategorizador de assinaturas**: dado uma descrição que já foi classificada como `subscriptions` (taxonomia da feature 28), determina **qual** subcategoria de assinatura — `streaming | gym | saas | news | app_subscription | other` (enum `SubscriptionSubcategory`, já existente em `polaris/db/enums.py` desde feature 03). O valor é gravado em `fixed_expense_template.subscription_subcategory` ou `credit_card_purchase.subscription_subcategory` (ambas colunas já existem no schema).

A feature **não é o classificador de categoria** (feature 29 entrega isso). Subcategoria é uma **dimensão ortogonal**: só faz sentido quando `category == subscriptions`. Para outras categorias, o campo permanece `None`. O subcategorizer roda **sequencialmente** depois do classifier principal — ou em batch sobre rows já marcadas como `subscriptions` mas com `subscription_subcategory IS NULL`.

Nota de escopo: o PRD §5.4.2 cita uma granularidade futura para alertas (`streaming_video`, `streaming_music`, `software_saas`, `cloud_storage`). O schema e o enum existentes no MVP já fecharam uma versão mais grossa (`streaming | gym | saas | news | app_subscription | other`); esta feature implementa o contrato **atual do schema**, não expande a taxonomia.

Conforme [use_cases.md §4](../../use_cases.md):

> Atribuição de `subscription_subcategory` (streaming, gym, saas, news, app_subscription, other)

E [PRD §5.2.1 Taxonomia — `subscriptions`](../../prd.md#521-taxonomia):

> `subscriptions`: streaming, academia, SaaS, jornais, apps recorrentes — Perspectiva principal: Qualidade de vida

A subcategoria é útil para:

1. **Detecção de padrões** (PRD §5.3) — "Você gasta X% com streaming" é mais informativo que "X% com subscriptions"
2. **Alertas direcionados** (PRD §5.4.2 / catálogo) — "academia inativa há 3 meses" requer saber `gym` especificamente
3. **Debate** (PRD §6.2.2 Qualidade de vida) — agente QoL pondera streaming vs. gym vs. SaaS de forma diferente
4. **CLI / chat** ("quanto gasto em streaming?") — `get_spend_by_subscription_subcategory` futura

A feature **não modifica os 2 wrappers de classifier existentes** (features 30, 31). O subcategorizer é um classificador **separado** (`SubscriptionSubcategorizer`) com Pydantic schema próprio + prompt próprio. Razões:

- LLM call separado mantém o **prompt focado** — taxonomia `subscriptions.subcategories` tem só 6 valores e regras curtas; misturar com taxonomia principal de 11 valores polui ambos
- **Custo controlado**: subcategorizer só roda quando `category == subscriptions`, que é uma fração das transações; cobrar 2 LLM calls por toda transação é desperdício
- **Cache separado fica fora do escopo desta feature** — schema atual não tem tabela equivalente a `transaction_category_cache` para subcategoria. Decisão MVP: **não cachear** subcategoria (overhead pequeno, fração baixa de transações). Se virar gargalo, cria-se `subscription_subcategory_cache` em iteração futura (out of scope here)

A feature entrega:

1. **`SubscriptionSubcategorizer`** em `polaris/classification/subscription.py`:
   - Pydantic schema `_LLMSubscriptionOutput(BaseModel)` com `is_subscription: bool`, `subcategory: SubscriptionSubcategory | None`
   - `def classify_subscription(self, description: str) -> SubscriptionResult` (orchestration/adapter, sem `domain/`)
   - Resultado: `SubscriptionResult(is_subscription: bool, subcategory: SubscriptionSubcategory | None, confidence: Literal[low,medium,high])`
   - Fallback: `StructuredOutputError` → `SubscriptionResult(False, None, "low")` com `WARNING`. Razão: degradação aceitável (campo permanece `None`; queryável depois)
   - Função `function_role = "subscription_subcategorizer"` em `llm_usage`

2. **Métodos de aplicação nas slices** que persistem o resultado:
   - `polaris/expenses/repository.py::FixedExpenseTemplateRepository.set_subscription_subcategory(template_id, subcategory)` — UPDATE direto da coluna; preserva o resto
   - `polaris/cards/repository.py::CreditCardPurchaseRepository.set_subscription_subcategory(purchase_id, subcategory)` — idem (`CreditCardPurchaseRepository` pode precisar ser criado se a feature 23 não criou — verificar)
   - **Idempotência**: chamar com mesmo valor → no-op silencioso; chamar com `None` → limpa o campo

3. **Helper de orquestração** (`polaris/classification/subscription.py::apply_subscription_subcategory_to_template` / `..._to_purchase`):
   - Busca o template/purchase pelo id
   - Se `category != "subscriptions"` → no-op (warning); subcategoria só faz sentido em assinaturas
   - Chama `SubscriptionSubcategorizer.classify_subscription(description)`
   - Se `result.is_subscription` and `result.subcategory is not None` → grava via repo
   - Se `not result.is_subscription` → no-op (descrição não parece assinatura mesmo que category seja `subscriptions`; sinal de re-classificação manual no futuro)

A feature **não** roda batch automaticamente (cron job que percorre rows com `subscription_subcategory IS NULL` é feature futura no bloco 1.6 ou 1.4). Entrega só os componentes; orquestração final é do caller (parsers, tools, ou eventual job).

Destrava: features futuras de detecção de padrão (`subscription_subcategory` filterable), alertas categoria-específicos, e tools_expenses (`get_spend_by_subscription_subcategory`).

---

## Referência nos Specs

- CLAUDE.md: "DDD incremental — orchestration/adapter slice (`classification/`) ganha helpers conforme regra emerge"; "LLM via wrapper canônico"; "Pydantic v2 obrigatório"
- prd.md: [§5.2.1 Taxonomia — subscriptions](../../prd.md#521-taxonomia); [§5.3 Detecção de padrões](../../prd.md#53-detecção-de-padrões); [§5.4.2 Catálogo de alertas](../../prd.md#542-catálogo-de-alertas) — alguns alertas dependem de subcategoria (e.g., academia)
- schema.md: [`fixed_expense_template.subscription_subcategory`](../../schema.md#fixed_expense_template), [`credit_card_purchase.subscription_subcategory`](../../schema.md#credit_card_purchase) — colunas nullable, enum `SubscriptionSubcategory`
- tools.md: — (esta feature não expõe tool; futuras tools_expenses consumirão o resultado)
- use_cases.md: §4 ("Atribuição de `subscription_subcategory`")

---

## Arquivos Envolvidos

**Criar:**

- `polaris/classification/subscription.py`:
  - `class _LLMSubscriptionOutput(BaseModel)`:
    - `is_subscription: bool` — primeiro filtro: o LLM decide se a descrição **é mesmo** uma assinatura (defesa: feature 29 pode ter classificado como `subscriptions` mas, raramente, errado — o subcategorizer dá uma segunda chance de discriminar)
    - `subcategory: SubscriptionSubcategory | None` — None se `is_subscription=False`
    - `model_config = ConfigDict(extra="forbid")`
  - `@dataclass(frozen=True) class SubscriptionResult`:
    - `is_subscription: bool`
    - `subcategory: SubscriptionSubcategory | None`
    - `confidence: Literal["low", "medium", "high"]`
    - `description_normalized: str`
    - `source: Literal["llm", "fallback"]`
  - `def build_subscription_system_prompt() -> str`:
    - Lista os 6 valores de `SubscriptionSubcategory` com descrições em inglês
    - Inclui regras: "if not a subscription (e.g., one-time purchase miscategorized), set is_subscription=False and subcategory=null"
    - "`other` is for legitimate subscriptions that don't fit the 5 specific buckets (e.g., a magazine that's not news, a hobby club)"
  - `def build_subscription_human_prompt(description_normalized: str) -> str` — sem few-shot por enquanto (decisão MVP)
  - `class SubscriptionSubcategorizer`:
    - `def __init__(self, session: Session) -> None`
    - `def classify_subscription(self, description: str) -> SubscriptionResult`
    - Lógica análoga ao `TransactionClassifier` (feature 29): normaliza, monta prompts, `get_llm("subscription_subcategorizer", session=session)`, `structured_output(...)`, fallback em `StructuredOutputError`
    - Empty description → `SubscriptionResult(False, None, "low", "", "fallback")` sem chamar LLM
  - `def apply_subscription_subcategory_to_template(session: Session, *, template_id: str, description: str | None = None) -> SubscriptionResult`:
    - Carrega `template` via `FixedExpenseTemplateRepository.find_by_id(template_id)` — método deve ser adicionado se ainda não existir; usa `description` arg ou `template.description`
    - Se `template.category != "subscriptions"` → log `warning` + retorna `SubscriptionResult(False, None, "low", "", "fallback")` (no-op)
    - Chama `SubscriptionSubcategorizer.classify_subscription(description)`
    - Se `result.is_subscription` and `result.subcategory` → `repo.set_subscription_subcategory(template_id, result.subcategory)`
    - Retorna o resultado para o caller decidir UX
  - `def apply_subscription_subcategory_to_purchase(session: Session, *, purchase_id: str, description: str | None = None) -> SubscriptionResult` — análogo para `CreditCardPurchase`
- `polaris/classification/__init__.py` (estender) — re-exporta `SubscriptionSubcategorizer`, `SubscriptionResult`, `apply_subscription_subcategory_to_template`, `apply_subscription_subcategory_to_purchase`
- `tests/unit/classification/test_subscription_prompts.py` — prompts puros
- `tests/integration/classification/test_subscription_subcategorizer.py` — service + apply helpers

**Modificar:**

- `polaris/expenses/repository.py` (`FixedExpenseTemplateRepository`):
  - Adicionar `find_by_id(template_id: str) -> FixedExpenseTemplate | None` se ainda não existir (no código atual ainda não existe)
  - Adicionar `def set_subscription_subcategory(self, template_id: str, subcategory: SubscriptionSubcategory | None) -> None`:
    - UPDATE direto via `session.execute(update(...).where(id=template_id).values(subscription_subcategory=subcategory))`
    - Flush; sem return
    - Idempotente: setar mesmo valor é no-op (UPDATE roda mas resultado igual); setar `None` limpa
- `polaris/cards/repository.py` — adicionar (ou criar) `CreditCardPurchaseRepository` se ainda não existe na slice. Verificar:
  - Se já existe → adicionar `find_by_id(purchase_id)` se ausente e `set_subscription_subcategory(purchase_id, subcategory)`
  - Se não existe → a feature 23 entregou `InvoiceRepository`; para purchases pode ter `PurchaseRepository` ou métodos misturados. **Verificar a slice antes de criar**. Se necessário criar:
    ```python
    class CreditCardPurchaseRepository:
        def __init__(self, session: Session) -> None:
            self.session = session

        def set_subscription_subcategory(
            self, purchase_id: str, subcategory: SubscriptionSubcategory | None
        ) -> None:
            self.session.execute(
                update(CreditCardPurchaseModel)
                .where(CreditCardPurchaseModel.id == purchase_id)
                .values(subscription_subcategory=subcategory)
            )
            self.session.flush()
    ```

---

## Critérios de Aceitação

**`_LLMSubscriptionOutput`**

- [ ] Aceita `{"is_subscription": true, "subcategory": "streaming"}` → `subcategory == SubscriptionSubcategory.streaming`
- [ ] Aceita `{"is_subscription": false, "subcategory": null}`
- [ ] Rejeita `{"is_subscription": true, "subcategory": null}`? — **NÃO**, aceita (LLM pode dizer "é assinatura mas não sei qual"). Coerção para `subcategory == None` é interpretada pelo caller como "use `other`"
- [ ] Rejeita `subcategory="STREAMING"` (case-sensitive)
- [ ] Rejeita `subcategory="other_thing"` (fora do enum)
- [ ] Rejeita campos extras (`extra="forbid"`)
- [ ] **Verificar**: `is_subscription=False` mas `subcategory="streaming"` é inconsistente — aceitar (Pydantic não valida cross-field aqui), e tratar no service (forçar `subcategory=None` se `not is_subscription`)

**Prompts**

- [ ] `build_subscription_system_prompt()` em inglês, lista 6 subcategorias com descrições
- [ ] Inclui regra: "If the description is NOT a subscription, set is_subscription=False and subcategory=null"
- [ ] Inclui regra: "`other` is for legitimate subscriptions outside the 5 specific buckets"
- [ ] `build_subscription_human_prompt("netflix.com")` inclui exatamente `"netflix.com"` e instrução
- [ ] Determinístico

**`SubscriptionSubcategorizer.classify_subscription`**

- [ ] Caso feliz: `"Netflix"` → `SubscriptionResult(is_subscription=True, subcategory=streaming, confidence="high", description_normalized="netflix", source="llm")`
- [ ] LLM retorna `is_subscription=False` → `SubscriptionResult(False, None, ..., source="llm")`
- [ ] LLM retorna `is_subscription=True` mas `subcategory=None` → service coerge para `subcategory=other` (ou retorna `subcategory=None` literal? — **decisão**: retorna `subcategory=other` porque "é assinatura mas não sabe qual" é exatamente o caso `other`)
- [ ] LLM retorna `is_subscription=False` mas `subcategory="streaming"` → service força `subcategory=None` (consistência)
- [ ] `StructuredOutputError` → fallback `SubscriptionResult(False, None, "low", normalized, "fallback")` com `WARNING`
- [ ] `BudgetExceededError` propaga
- [ ] Empty description → fallback sem chamar LLM
- [ ] LLM call com `function_role = "subscription_subcategorizer"` — verificável via `llm_usage`

**`apply_subscription_subcategory_to_template`**

- [ ] Template existe + `category == "subscriptions"` + LLM detect streaming → `template.subscription_subcategory = streaming` no DB; retorna result
- [ ] Template existe + `category != "subscriptions"` (ex.: `food`) → no-op; retorna fallback result; log warning
- [ ] Template existe + LLM `is_subscription=False` → `template.subscription_subcategory` permanece `None` (não modificado); retorna result
- [ ] Template existe + LLM `subcategory=other` → grava `other` no DB
- [ ] Template não existe → log warning + retorna fallback (não levanta — defensivo no boundary com DB)
- [ ] `description=None` → usa `template.description`
- [ ] `description="..."` explícito → usa o valor passado (caso o caller queira overridar)
- [ ] Idempotente: rodar 2× com mesma descrição/resposta → DB acaba com mesmo valor; sem efeitos colaterais

**`apply_subscription_subcategory_to_purchase`**

- [ ] Análogo, mas opera sobre `credit_card_purchase`
- [ ] Purchase existe + `category == "subscriptions"` (após feature 28 adicionar coluna) + LLM detect saas → grava `saas`
- [ ] Purchase existe + `category != "subscriptions"` → no-op
- [ ] Purchase não existe → no-op + warning

**Repository**

- [ ] `FixedExpenseTemplateRepository.set_subscription_subcategory(template_id, streaming)` → SELECT subsequente devolve `subscription_subcategory == streaming`
- [ ] `set_subscription_subcategory(template_id, None)` → SELECT devolve `None` (limpa)
- [ ] `set_subscription_subcategory("inexistente", streaming)` → no-op silencioso (`UPDATE WHERE id=...` não casa nada)
- [ ] Análogo para `CreditCardPurchaseRepository.set_subscription_subcategory`

**Tests (unit)**

- [ ] `test_llm_subscription_output_accepts_valid`
- [ ] `test_llm_subscription_output_accepts_subscription_with_null_subcategory`
- [ ] `test_llm_subscription_output_rejects_unknown_subcategory`
- [ ] `test_llm_subscription_output_rejects_extra_fields`
- [ ] `test_build_subscription_system_prompt_includes_all_6_subcategories`
- [ ] `test_build_subscription_system_prompt_includes_design_rules`
- [ ] `test_build_subscription_human_prompt_includes_description`

**Tests (integration)**

- [ ] `test_classify_subscription_streaming` — mock LLM retorna `(True, streaming, high)`; result tem `is_subscription=True, subcategory=streaming, source=llm`
- [ ] `test_classify_subscription_not_subscription` — mock LLM retorna `(False, None, medium)`; result tem `is_subscription=False, subcategory=None`
- [ ] `test_classify_subscription_inconsistent_force_none` — mock retorna `(False, "streaming", high)`; service força `subcategory=None`
- [ ] `test_classify_subscription_no_subcategory_coerce_other` — mock retorna `(True, None, low)`; service substitui `subcategory=other`
- [ ] `test_classify_subscription_structured_output_error_falls_back`
- [ ] `test_classify_subscription_budget_exceeded_propagates`
- [ ] `test_classify_subscription_empty_description_skips_llm`
- [ ] `test_classify_subscription_records_llm_usage` — usar chamada LangChain real interceptada por `respx` strict (sem patch de `structured_output`) e verificar `function_role = "subscription_subcategorizer"`
- [ ] `test_apply_to_template_writes_subcategory` — pre-popular template `category=subscriptions`; chamar `apply_subscription_subcategory_to_template(session, template_id=..., description="Netflix")`; SELECT mostra `subscription_subcategory=streaming`
- [ ] `test_apply_to_template_skips_when_category_not_subscriptions` — template com `category=food`; apply → log warning; SELECT `subscription_subcategory=None` (sem alteração)
- [ ] `test_apply_to_template_handles_missing_template`
- [ ] `test_apply_to_template_idempotent` — 2 calls; DB final igual ao após 1ª
- [ ] `test_apply_to_template_uses_template_description_when_arg_missing`
- [ ] `test_apply_to_purchase_writes_subcategory`
- [ ] `test_apply_to_purchase_skips_when_category_not_subscriptions`
- [ ] `test_repository_set_subscription_subcategory_writes`
- [ ] `test_repository_set_subscription_subcategory_clears_with_none`
- [ ] `test_repository_set_subscription_subcategory_noop_when_id_missing`
- [ ] `pytest tests/unit/classification tests/integration/classification tests/integration/expenses tests/integration/cards` passa
- [ ] `ruff check polaris tests` passa

**Convenções**

- [ ] Slice `classification/` cresce com `subscription.py` (orchestration/adapter)
- [ ] `_LLMSubscriptionOutput` Pydantic v2 com `extra="forbid"`
- [ ] LLM call via `get_llm` + `structured_output`
- [ ] Code em inglês
- [ ] Logs em inglês via `loguru`
- [ ] Sem `print`

---

## Fora do Escopo

- **Cache de subcategoria** — fora; sem `subscription_subcategory_cache` table no schema. Decisão MVP: subcategorizer roda sem cache. Iteração futura se virar gargalo.
- **Few-shot para subcategoria** — fora; sem fonte de correções persistidas (não há `subscription_subcategory_cache` com `source=user_correction`). Adicionável quando a tool de correção (futuro `correct_subscription_subcategory`) existir.
- **Tool `correct_subscription_subcategory`** — fora; user pode corrigir manualmente via SQL ou via tool genérica futura. Não está na tools.md atual.
- **Cron job que percorre rows `category=subscriptions AND subscription_subcategory IS NULL`** — fora; feature futura. Esta feature 32 entrega o componente; chamada manual via Python REPL ou via tool é suficiente para MVP.
- **Integração automática nos parsers (19, 22, 23)** — fora; parsers continuam gravando `subscription_subcategory=None`. Subcategorizer roda como pós-passo (orquestrado por outra feature).
- **Subcategorizer para `bank_transaction`** — fora; PRD não pede. `bank_transaction` carrega `category` mas não `subscription_subcategory`; assinaturas pagas via débito automático ficam só com `category=subscriptions`. Adicionável se UX pedir.
- **Tipos de assinatura customizados** (usuário define "video games" como subcategoria) — fora; enum é fixo. Evolução pra tabela só se demanda surgir.
- **Detecção de mudança de assinatura** ("Netflix subiu de plano") — fora; é caso de mudança de `default_value`, ortogonal à subcategoria.
- **Pricing tier dentro de subcategoria** (Netflix Basic vs. Premium) — fora; enum é grosseiro por design.
