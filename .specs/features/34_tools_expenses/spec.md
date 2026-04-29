# Feature 34 — tools_expenses

## Objetivo

Entregar o **grupo `expenses`** de tools — o maior dos 6 do MVP, cobrindo **gastos fixos** (templates + entries), **transações bancárias** e **agregações por categoria**. É o grupo do dia-a-dia financeiro: marcar pagamento, listar contas do mês, perguntar "quanto gastei em alimentação?", corrigir categoria de uma transação, adicionar gasto pontual, atualizar mensalidade. Sem ele, todos os fluxos de uso cotidiano de PRD §9.3, §9.6 e §9.7 ficam inacessíveis via chat.

A feature entrega ~13 tools registradas em `polaris/tools/expenses.py::get_tools()`, expostas ao LLM no Turno 2 quando o orquestrador (feature 33) escolhe `route_to_expenses`. Cada tool segue o **contrato `Result`** da feature 33 (`Result.from_ok(data) | Result.from_fail(code, message, retry_hint)`) e usa **Pydantic v2** para schemas de input.

Tools entregues (alinhadas com tools.md §6.1):

| Tool                         | Tipo  | Função                                                                                                                                                                  |
| ---------------------------- | ----- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `list_expenses`              | read  | Lista `fixed_expense_entry` do mês corrente (ou `reference_month` específico): `description`, `due_date`, `value`, `paid`, `category`. Filtros opcionais `paid_only`, `unpaid_only`, `category` |
| `mark_expense_paid`          | write | Marca uma `entry` como paga via `entry_id` ou descrição+mês ambígua → erro com candidatos                                                                                |
| `update_expense_value`       | write | Sobrescreve `value` de uma entry específica do mês (ex.: "esse mês a escola subiu pra 1300")                                                                            |
| `add_expense_template`       | write | Cria `fixed_expense_template` novo (`description`, `default_value`, `due_day`, `category`, `kind`)                                                                       |
| `update_expense_template`    | write | Atualiza `default_value` / `due_day` / `category` de um template (ex.: "agora a escola é 1300 todo mês")                                                                |
| `disable_expense_template`   | write **destrutiva** | Marca template como `active=false` (ex.: "remove a academia"). Confirmação obrigatória                                                                       |
| `add_one_shot_expense`       | write | Cria `fixed_expense_entry` pontual (`template_id=None`) com descrição + valor + due_date + category — para gastos pontuais                                              |
| `list_expense_templates`     | read  | Lista master list (`fixed_expense_template` com `active=true` ou todos se `include_inactive=True`)                                                                       |
| `get_expense_history`        | read  | Histórico mensal de um template (todas as entries — pagas e não pagas) por `template_id` ou `description`                                                              |
| `get_transactions`           | read  | Lista `bank_transaction` filtrado por data (ponto ou range), categoria, valor mín/máx; paginação. Cobre `"detalha gastos do dia 12/04"` (PRD §9.3)                       |
| `get_spend_by_category`      | read  | Agregação por categoria em período (mês corrente, mês específico, últimos N meses, range). Soma de `bank_transaction.value` (apenas saídas — `value < 0`)                |
| `correct_transaction_category` | write | Atualiza categoria de uma transação. Discrimina por `source_type` (`bank_transaction` | `credit_card_invoice_line` | `fixed_expense_entry`); para line, resolve `purchase_id` e atualiza `credit_card_purchase.category` (PRD §9.7, notes.md feature 28). Atualiza `transaction_category_cache` com `source=user_correction` |

Decisões deliberadas:

- **Tools são funções LangChain via `StructuredTool.from_function`**, registradas no `get_tools()` do módulo. Schema Pydantic v2 (input) + assinatura Python (`def tool_x(args: ToolXInput) -> Result`) fica no mesmo arquivo para colocação. Saída é sempre `Result`; LangChain serializa `Result.to_dict()` antes de mandar ao LLM via `ToolMessage`.
- **Cada tool abre sessão própria** (`with get_session() as s:`) — tools são entry points (controllers do CLAUDE.md §"Camadas"), commit/rollback é responsabilidade delas, não do `run_orchestrator`. Padrão `owns_session` (notes.md feature 10/18/19/20). Service do slice (`ExpensesService`) não comita.
- **Tools delegam aos services existentes** — `list_expenses` → `ExpensesService.list_entries(reference_month, ...)`, `mark_expense_paid` → `ExpensesService.mark_paid(entry_id)`, etc. Esta feature 34 estende `ExpensesService` com métodos faltantes (a maioria já está em features 22-27 + 24); novos métodos: `mark_paid`, `find_open_entries_by_description`, `add_one_shot_entry`, `update_template`, `disable_template`, `find_transactions`, `aggregate_spend_by_category`, `correct_category`.
- **`correct_transaction_category` discriminada** — `source_type` enum (`bank_transaction | credit_card_invoice_line | fixed_expense_entry`) governa a resolução. `credit_card_invoice_line` resolve `line.purchase_id` e atualiza `credit_card_purchase.category` (notes.md feature 28); `bank_transaction` atualiza direto; `fixed_expense_entry` atualiza direto E também chama `template.category = X` se `entry.template_id` existir (denormalização — PRD invariante "description e category são denormalizados, mas correção via chat é update explícito").
  - **Sub-decisão:** corrigir uma entry pontual (`template_id=None`) atualiza só a entry. Corrigir uma entry com template **propaga** ao template — semântica natural ("corrigir a categoria do iFood" = template + todas as entries futuras + esta atual), opt-out via `propagate_to_template: bool = True`. Logamos warning.
- **Cache de classificação**: `correct_transaction_category` chama `TransactionCategoryCacheRepository.upsert(description_normalized, category, source="user_correction")` para alimentar few-shot (feature 31). Helper de normalização vem do `polaris.classification.cache` da feature 30.
- **Autoreferenciação por descrição**: `mark_expense_paid` aceita `description` como fallback ao `entry_id` — orquestrador raramente terá ID; LLM passa "aluguel" e a tool resolve via `find_open_entries_by_description("aluguel", reference_month=current_month)`. Múltiplos matches → `Result.from_fail(invalid_args, "ambiguous: 2 entries match", retry_hint=<ids+descricoes>)`.
- **Período padrão = mês corrente.** `list_expenses(reference_month=None)` defaults pra `YYYY-MM` do `now`. `get_spend_by_category(period=None)` defaults pra mês corrente. `get_transactions(date_from=None, date_to=None)` defaults pra mês corrente.
- **Paginação**: `get_transactions` aceita `limit: int = 50`, `offset: int = 0`. Resposta inclui `total_count` + `has_more`. Sem cursor opaco (overkill MVP); offset OK em volumes single-user.
- **Valores em `bank_transaction.value` carregam sinal** — saídas são negativas (schema.md). `get_spend_by_category` agrega valores negativos como `abs()` para ficar amigável ao usuário; sinal preservado em `get_transactions`.
- **Validação de input em Pydantic v2** — `field_validator(mode="before")` para coercer datas (`"2026-04-12"` → `date`), valores monetários (string → `Decimal`), categorias (validar via `coerce_category` da feature 28). Tools NÃO repetem `try/except`; envelope `Result.from_fail(invalid_args, ...)` é construído pelo orquestrador quando Pydantic rejeitar (feature 33 captura `ValidationError`).
- **`disable_expense_template` é a única tool `write` destrutiva** desta feature. Marcada via `confirm: bool = False` no schema; `confirm=False` retorna `Result.from_fail(permission_denied, "you are about to disable template '<desc>'; reply confirm to proceed", retry_hint=...)`. Demais writes (mark_paid, update_value, etc.) são reversíveis e não exigem confirmação (tools.md §5).
- **`add_one_shot_expense` cria `fixed_expense_entry` com `template_id=None`** — schema permite (notes.md feature 22). Validação local: `description` não vazia, `value > 0`, `due_date` válido, `category` na taxonomia.
- **Sem novo schema de DB.** Todas as tabelas (`fixed_expense_template`, `fixed_expense_entry`, `bank_transaction`, `transaction_category_cache`, `credit_card_purchase`) já existem.
- **Tools retornam dicts simples no `data`** — listas de entries viram `[{id, description, due_date, value, paid, category}]`. Decimal serializado como string (`"1500.00"`) — JSON-friendly e LLM-friendly.

Esta feature **não** entrega: o orquestrador (feature 33), tools de cartão (feature 35), tools de forecast (feature 36), criação manual de cartão (feature 35: `add_card`).

Destrava: completa o caminho conversacional de PRD §9.3, §9.6, §9.7. Permite ao orquestrador realmente atender o dia-a-dia.

---

## Referência nos Specs

- CLAUDE.md: "Em `polaris/tools/`: 1 arquivo por grupo de tool"; "Pydantic v2 obrigatório"; "Service não comita; entrypoint owns UoW"; "Toda alteração em `category` valida via `coerce_category`"
- prd.md: [§5.1.1 Lista mestra de gastos fixos](../../prd.md#511-entrada-de-gastos-fixos--lista-mestra) (CRUD de templates); [§5.1.2 Materialização](../../prd.md#512-ciclo-mensal--materialização-automática) (entries); [§5.1.3 Tipos de gasto fixo](../../prd.md#513-tipos-de-gasto-fixo) (recurring vs long_term); [§5.1.4 Extrato bancário](../../prd.md#514-extrato-bancário) (bank_transaction); [§5.2.1 Taxonomia](../../prd.md#521-taxonomia) (validação `category`); [§9.3](../../prd.md#93-pergunta-cotidiana--consulta-direta-sem-debate); [§9.6](../../prd.md#96-marcar-pagamento-via-chat--comando-conversacional-sem-arquivo); [§9.7](../../prd.md#97-correção-de-classificação--feedback-loop-pro-classificador)
- tools.md: [§6.1 Grupo `expenses`](../../tools.md#61-grupo-expenses) — lista de tools previstas; [§4 Erros](../../tools.md#4-tratamento-de-erro); [§5 Confirmação](../../tools.md#5-confirmação-para-tools-write-destrutivas)
- schema.md: [`fixed_expense_template`](../../schema.md#fixed_expense_template), [`fixed_expense_entry`](../../schema.md#fixed_expense_entry), [`bank_transaction`](../../schema.md#bank_transaction), [`transaction_category_cache`](../../schema.md#transaction_category_cache), [`credit_card_purchase`](../../schema.md#credit_card_purchase) (consumida por `correct_transaction_category` quando `source_type=credit_card_invoice_line`)
- use_cases.md: §5 (todos os cenários cotidianos); §4 (correção de classificação)

---

## Arquivos Envolvidos

**Modificar:**

- `polaris/tools/expenses.py`:
  - **Substituir** o stub atual (`get_tools(context) -> []`) — popular com 13 tools; `context` pode ser ignorado nesta feature
  - Manter `register_group(...)` no import (auto-register feature 33)
  - Adicionar import de schemas Pydantic, types

**Criar (schemas Pydantic em arquivo separado para reuso e testabilidade):**

- `polaris/tools/_schemas/__init__.py` (vazio)
- `polaris/tools/_schemas/expenses.py`:
  - `class ListExpensesInput(BaseModel)`: `reference_month: str | None = None`, `paid_only: bool = False`, `unpaid_only: bool = False`, `category: str | None = None`
  - `class MarkExpensePaidInput(BaseModel)`: `entry_id: str | None = None`, `description: str | None = None`, `reference_month: str | None = None` — exatamente um de `entry_id` ou `description` obrigatório (`@model_validator`)
  - `class UpdateExpenseValueInput(BaseModel)`: `entry_id: str | None`, `description: str | None`, `reference_month: str | None`, `new_value: Decimal`
  - `class AddExpenseTemplateInput(BaseModel)`: `description: str`, `default_value: Decimal`, `due_day: int (Field(ge=1, le=31))`, `category: str`, `kind: ExpenseKind = ExpenseKind.recurring`, `subscription_subcategory: SubscriptionSubcategory | None = None`
  - `class UpdateExpenseTemplateInput(BaseModel)`: `template_id: str | None`, `description: str | None` — qualquer um identifica; `new_default_value: Decimal | None = None`, `new_due_day: int | None`, `new_category: str | None`
  - `class DisableExpenseTemplateInput(BaseModel)`: `template_id: str | None`, `description: str | None`, `confirm: bool = False`
  - `class AddOneShotExpenseInput(BaseModel)`: `description: str`, `value: Decimal`, `due_date: date`, `category: str`
  - `class ListExpenseTemplatesInput(BaseModel)`: `include_inactive: bool = False`
  - `class GetExpenseHistoryInput(BaseModel)`: `template_id: str | None`, `description: str | None`, `months_back: int = 12`
  - `class GetTransactionsInput(BaseModel)`: `date_from: date | None`, `date_to: date | None`, `category: str | None`, `min_value: Decimal | None`, `max_value: Decimal | None`, `limit: int = Field(default=50, le=200)`, `offset: int = 0`
  - `class GetSpendByCategoryInput(BaseModel)`: `reference_month: str | None`, `months_back: int | None`, `date_from: date | None`, `date_to: date | None` — exatamente um modo
  - `class CorrectTransactionCategoryInput(BaseModel)`: `source_type: Literal["bank_transaction", "credit_card_invoice_line", "fixed_expense_entry"]`, `record_id: str`, `new_category: str`, `propagate_to_template: bool = True`
- Cada schema com `field_validator` para `category` (delega a `coerce_category`), `reference_month` (formato `YYYY-MM`), `description` (strip + non-empty)

**Modificar:**

- `polaris/expenses/service.py`:
  - Adicionar métodos públicos:
    - `list_entries(reference_month, *, paid_only=False, unpaid_only=False, category=None) -> list[FixedExpenseEntry]`
    - `mark_paid(entry_id=None, description=None, reference_month=None) -> FixedExpenseEntry` — levanta `EntryNotFoundError` ou `AmbiguousEntryError(candidates)`
    - `update_entry_value(entry_id, new_value)` ou via descrição+mês
    - `add_template(description, default_value, due_day, category, kind, subscription_subcategory) -> FixedExpenseTemplate`
    - `update_template(template_id_or_description, *, new_default_value=None, new_due_day=None, new_category=None) -> FixedExpenseTemplate`
    - `disable_template(template_id_or_description, *, confirmed) -> FixedExpenseTemplate`
    - `add_one_shot_entry(description, value, due_date, category) -> FixedExpenseEntry` — `template_id=None`
    - `list_templates(*, include_inactive=False) -> list[FixedExpenseTemplate]`
    - `get_template_history(template_id_or_description, *, months_back=12) -> list[FixedExpenseEntry]`
    - `find_transactions(*, date_from, date_to, category=None, min_value=None, max_value=None, limit=50, offset=0) -> tuple[list[BankTransaction], int]` — retorna `(rows, total_count)`
    - `aggregate_spend_by_category(*, reference_month=None, months_back=None, date_from=None, date_to=None) -> dict[str, Decimal]`
    - `correct_category(source_type, record_id, new_category, *, propagate_to_template=True) -> dict` — retorna `{"updated": "credit_card_purchase", "old": "leisure_and_personal", "new": "transport"}` etc.
- `polaris/expenses/repository.py`:
  - `FixedExpenseEntryRepository`: adicionar `find_open_by_description(description, reference_month) -> list[FixedExpenseEntry]`, `find_by_id(entry_id)`, `update_value(entry_id, value)`, `mark_paid(entry_id, paid_at)`, `find_by_template_recent(template_id, months_back)`
  - `FixedExpenseTemplateRepository`: adicionar `find_by_description(description) -> FixedExpenseTemplate | None`, `update_fields(template_id, **fields)`, `disable(template_id, *, now)`
  - `BankTransactionRepository`: adicionar `query(date_from, date_to, category, min_value, max_value, limit, offset) -> tuple[list, int]`, `aggregate_by_category(date_from, date_to) -> dict[str, Decimal]`, `update_category(transaction_id, category)`
- `polaris/cards/repository.py`:
  - `CreditCardInvoiceLineRepository`: adicionar `find_by_id(line_id) -> InvoiceLine | None` (ou estender `InvoiceRepository` para resolver line→purchase) — necessário para `correct_transaction_category` com `source_type=credit_card_invoice_line`
  - `CreditCardPurchaseRepository`: adicionar `update_category(purchase_id, new_category)` (já tem `set_subscription_subcategory` da feature 32 — segue padrão)
- `polaris/expenses/domain/exceptions.py`:
  - Adicionar `EntryNotFoundError`, `AmbiguousEntryError(ConversationDomainError)` com atributo `candidates: list[FixedExpenseEntry]`, `TemplateNotFoundError`, `AmbiguousTemplateError`

**Não modificar:**

- `polaris/tools/{cards,forecasts,alerts,analysis,system}.py` — esta feature toca só `expenses.py`
- Schema do banco — sem migration

**Tests:**

- `tests/unit/tools/__init__.py` (vazio)
- `tests/unit/tools/test_expenses_schemas.py` — Pydantic schemas validam input válido, rejeitam inválido (formato de mês, valor negativo, categoria fora da taxonomia, mutual exclusion entre entry_id/description)
- `tests/unit/expenses/test_service_extensions.py` — métodos novos testados unit (sem DB, mocks de repos)
- `tests/integration/expenses/test_service_extensions.py` — service end-to-end com SQLite efêmero (mark_paid, update_value, list, aggregate)
- `tests/integration/tools/test_tools_expenses.py` — invocar tools como o LLM faria; assert envelope `Result`
- `tests/integration/tools/test_correct_transaction_category.py` — 3 cenários (`bank_transaction`, `credit_card_invoice_line`, `fixed_expense_entry`) + propagação ao template

---

## Critérios de Aceitação

**Schemas Pydantic**

- [ ] Cada `<Tool>Input` é `BaseModel` Pydantic v2; `model_config = ConfigDict(extra="forbid")` para rejeitar args desconhecidos
- [ ] `field_validator` para `category` valida via `coerce_category` (feature 28); rejeita string fora da taxonomia
- [ ] `field_validator` para `reference_month` valida formato `YYYY-MM` (regex `^\d{4}-(0[1-9]|1[0-2])$`); rejeita `"2026-13"`
- [ ] `MarkExpensePaidInput`: `model_validator` rejeita se ambos `entry_id` E `description` são `None` ou ambos são populados
- [ ] `GetSpendByCategoryInput`: validador exige exatamente um modo (`reference_month` xor `months_back` xor `(date_from, date_to)`)
- [ ] `Decimal` com mais de 2 casas decimais é truncado/arredondado conservadoramente (`Field(decimal_places=2)`)

**Tools — `list_expenses`**

- [ ] Sem args → retorna entries do mês corrente (todas — pagas e não pagas)
- [ ] `paid_only=True` → só pagas
- [ ] `unpaid_only=True` → só não pagas
- [ ] `category="food"` → só entries com categoria "food"
- [ ] `reference_month="2026-04"` → entries do mês especificado
- [ ] Retorno: `Result.from_ok({"entries": [...], "total_count": N, "reference_month": "2026-04"})`
- [ ] Cada entry no retorno tem keys `id, description, due_date, value, paid, paid_at, category, template_id`; `value` em string (`"1500.00"`)
- [ ] Lista vazia → `Result.from_ok({"entries": [], "total_count": 0, ...})`
- [ ] `paid_only=True E unpaid_only=True` → `Result.from_fail(invalid_args, "paid_only and unpaid_only are mutually exclusive")` (validador Pydantic)

**Tools — `mark_expense_paid`**

- [ ] `entry_id=<uuid>` válido → marca `paid=true`, `paid_at=now`; retorna `Result.from_ok({"entry_id": "...", "description": "...", "paid_at": "..."})`
- [ ] `description="aluguel"` (sem entry_id) e único match no mês corrente → marca paga
- [ ] `description="x"` com 0 matches → `Result.from_fail(not_found, "no open entry matching 'x' in 2026-04")`
- [ ] `description="x"` com múltiplos matches → `Result.from_fail(invalid_args, "multiple matches", retry_hint="<list of candidates with id+description>")`
- [ ] `entry_id` inexistente → `Result.from_fail(not_found, ...)`
- [ ] Tool não exige `confirm=True` (write aditiva, reversível via `update_value` ou re-marcação)

**Tools — `update_expense_value`**

- [ ] Atualiza `value` da entry específica (não do template)
- [ ] Aceita `entry_id` OU (`description` + `reference_month`) — mesma resolução que `mark_expense_paid`
- [ ] `new_value <= 0` → rejeitado por Pydantic (`Field(gt=0)`)
- [ ] Retorno: `Result.from_ok({"entry_id": ..., "old_value": "1200.00", "new_value": "1300.00"})`

**Tools — `add_expense_template`**

- [ ] Cria template com `description`, `default_value`, `due_day`, `category`, `kind`
- [ ] `kind` default `recurring`; aceita `long_term` apenas se `commitment_id` for fornecido (validação de spec.md schema)
- [ ] `description` duplicada (case-insensitive) → `Result.from_fail(invalid_args, "template already exists with description '...'", retry_hint="use update_expense_template to modify")`
- [ ] **Não** dispara materialização automática — o job materializa no dia 1 (PRD §5.1.2). Aviso no `data`: `"materialization_note": "this template will be materialized on the 1st of next month"`

**Tools — `update_expense_template`**

- [ ] Pelo menos um de `new_default_value` / `new_due_day` / `new_category` deve ser fornecido (`model_validator`)
- [ ] Atualiza só os campos fornecidos
- [ ] **Não** retroage sobre entries existentes (PRD invariante "denormalização — mudança no template não retroage")
- [ ] Retorno inclui `old` e `new` valores dos campos modificados

**Tools — `disable_expense_template`** (destrutiva)

- [ ] `confirm=False` (default) → `Result.from_fail(permission_denied, "you are about to disable template '<desc>' (current default_value=R$ X)", retry_hint="reply confirm to proceed")`
- [ ] `confirm=True` → marca `active=false`, `disabled_at=now`; retorna `Result.from_ok({"template_id": ..., "description": ...})`
- [ ] Template já inativo → `Result.from_fail(invalid_args, "already disabled")`
- [ ] **Entries futuras** (mês ainda não materializado) — não cria; entries do mês corrente permanecem (verdade histórica, schema.md invariante)

**Tools — `add_one_shot_expense`**

- [ ] Cria `fixed_expense_entry` com `template_id=None`
- [ ] Validação: `description` não vazia, `value > 0`, `due_date` no futuro ou no mês corrente (warning se passado), `category` na taxonomia
- [ ] Retorna `Result.from_ok({"entry_id": ..., "description": ..., "value": "...", "due_date": "...", "category": "..."})`

**Tools — `list_expense_templates`**

- [ ] Sem args → só `active=true`
- [ ] `include_inactive=True` → todos
- [ ] Cada item: `id, description, default_value, due_day, category, kind, active, subscription_subcategory`

**Tools — `get_expense_history`**

- [ ] `template_id=<uuid>` ou `description="..."` (resolve via `find_by_description`); retorna entries dos últimos `months_back` meses
- [ ] Resposta: `{"template_id": ..., "description": ..., "entries": [{"reference_month", "value", "paid", "paid_at"}, ...]}`
- [ ] Ordenado por `reference_month` desc

**Tools — `get_transactions`**

- [ ] Sem args → mês corrente, todas as categorias, sem filtro de valor, `limit=50`
- [ ] `date_from` + `date_to` definem range; só `date_from` → `date_to=date_from+1day`
- [ ] `category` filtra
- [ ] `min_value` / `max_value` filtram em `abs(value)` (saídas e entradas)
- [ ] Resposta: `{"transactions": [...], "total_count": ..., "has_more": ..., "limit": ..., "offset": ...}`
- [ ] Cada transaction: `{id, occurred_at, value (com sinal), description, category, raw_description, entry_id (nullable)}`
- [ ] `limit > 200` rejeitado por Pydantic

**Tools — `get_spend_by_category`**

- [ ] Modo `reference_month`: agrega `bank_transaction` no mês especificado
- [ ] Modo `months_back=3`: últimos 3 meses (do `now`)
- [ ] Modo `(date_from, date_to)`: range custom
- [ ] **Apenas saídas** — `value < 0`; somatório usa `abs()` para output positivo
- [ ] Resposta: `{"period": "...", "by_category": {"food": "1234.56", "transport": "456.78", ...}, "total_outflows": "..."}`
- [ ] Categoria sem gastos no período não aparece (não `0.00` zero-fill)

**Tools — `correct_transaction_category`**

- [ ] `source_type="bank_transaction"`, `record_id=<uuid>` → atualiza `bank_transaction.category`
- [ ] `source_type="credit_card_invoice_line"`, `record_id=<line_uuid>` → resolve `line.purchase_id` → atualiza `credit_card_purchase.category`. Retorno inclui `{"updated": "credit_card_purchase", "purchase_id": ...}` (re-interpretação documentada em notes.md feature 28)
- [ ] `source_type="fixed_expense_entry"`, `record_id=<entry_uuid>`, `propagate_to_template=True` (default) E `entry.template_id != None` → atualiza `entry.category` E `template.category` E **todas as entries futuras** com `template_id == entry.template_id` E `reference_month >= current_month`. **Não** atualiza entries passadas (verdade histórica)
- [ ] `propagate_to_template=False` → atualiza só a entry; log warning
- [ ] Sempre atualiza `transaction_category_cache` com `description_normalized` da transação E `source="user_correction"` (alimenta few-shot da feature 31)
- [ ] `record_id` inexistente → `Result.from_fail(not_found, ...)`
- [ ] `new_category` fora da taxonomia → rejeitado por Pydantic via `coerce_category`
- [ ] Retorno: `{"old_category": "leisure_and_personal", "new_category": "transport", "updated": "<table>", "cache_updated": True}`

**Registry**

- [ ] `polaris/tools/expenses.py::get_tools(context)` retorna **13 tools** após esta feature
- [ ] Importar `polaris.tools` carrega o grupo (auto-register continua intacto da feature 33)
- [ ] `get_group("expenses").get_tools(context)` retorna lista não-vazia, cada elemento é `StructuredTool` (LangChain)
- [ ] Cada tool tem nome em snake_case alinhado com tools.md §6.1: `list_expenses`, `mark_expense_paid`, etc.

**Tests (unit)**

- [ ] `test_list_expenses_input_validates_reference_month_format`
- [ ] `test_list_expenses_input_rejects_paid_and_unpaid_both_true`
- [ ] `test_mark_paid_input_requires_exactly_one_identifier`
- [ ] `test_correct_category_input_validates_source_type_enum`
- [ ] `test_get_spend_by_category_input_requires_one_mode`
- [ ] `test_add_expense_template_input_rejects_invalid_due_day`
- [ ] `test_add_expense_template_input_validates_category_via_coerce`
- [ ] Service unit tests cobrem cada método novo (com repo mockado): `list_entries`, `mark_paid` (3 cenários), `update_entry_value`, `add_template`, `update_template`, `disable_template`, `add_one_shot_entry`, `correct_category` (3 source_types)

**Tests (integration)**

- [ ] `test_list_expenses_returns_current_month`
- [ ] `test_list_expenses_filters_paid_only`
- [ ] `test_mark_paid_by_id`
- [ ] `test_mark_paid_by_description_unique`
- [ ] `test_mark_paid_by_description_ambiguous`
- [ ] `test_mark_paid_no_match`
- [ ] `test_update_expense_value`
- [ ] `test_add_expense_template_creates`
- [ ] `test_add_expense_template_duplicate_rejects`
- [ ] `test_update_expense_template_partial_fields`
- [ ] `test_disable_expense_template_requires_confirm`
- [ ] `test_disable_expense_template_with_confirm`
- [ ] `test_add_one_shot_expense_no_template`
- [ ] `test_list_expense_templates_excludes_inactive_by_default`
- [ ] `test_get_expense_history_orders_by_month_desc`
- [ ] `test_get_transactions_filters_by_category`
- [ ] `test_get_transactions_filters_by_date_range`
- [ ] `test_get_transactions_pagination`
- [ ] `test_get_spend_by_category_current_month`
- [ ] `test_get_spend_by_category_months_back`
- [ ] `test_get_spend_by_category_only_outflows`
- [ ] `test_correct_category_bank_transaction`
- [ ] `test_correct_category_invoice_line_resolves_purchase`
- [ ] `test_correct_category_entry_propagates_to_template`
- [ ] `test_correct_category_entry_no_propagate_when_flag_false`
- [ ] `test_correct_category_updates_cache_user_correction`
- [ ] `test_correct_category_invalid_record_id`
- [ ] `test_correct_category_invalid_category`

**Convenções**

- [ ] Code em inglês; mensagens estruturadas (`message`, `retry_hint`) em inglês — a tradução pra prosa pt-BR fica com o LLM no Turno 2
- [ ] `loguru` em logs internos; sem `print`
- [ ] Tools usam `with get_session() as session:` + try/except commit/rollback (entrypoint pattern)
- [ ] `ExpensesService` não comita; entrypoint é a tool function
- [ ] Pydantic v2 em todos os schemas
- [ ] Sem migration de schema
- [ ] `pytest` (suíte completa) passa
- [ ] `ruff check polaris tests` passa

---

## Fora do Escopo

- **Tools de cartão** — feature [`35_tools_cards`](../35_tools_cards/spec.md). `list_cards`, `add_card`, `list_invoices`, etc.
- **Tools de forecast** — feature [`36_tools_forecasts`](../36_tools_forecasts/spec.md). `forecast_month_close`, etc.
- **Tools de alerta** — feature [`37_tools_alerts`](../37_tools_alerts/spec.md).
- **Tools de análise (debate)** — feature [`38_tools_analysis`](../38_tools_analysis/spec.md). `evaluate_purchase` dispara o protocolo de debate.
- **Tools de sistema** — feature [`39_tools_system`](../39_tools_system/spec.md). `get_locale`, `get_llm_stats`, `update_market_rate`, etc.
- **Materialização sob demanda** — `add_expense_template` não força entries do mês corrente. O job mensal (feature 49) cobre. Materialização manual fica em CLI futura ou tool dedicada se aparecer caso real.
- **Quitação antecipada via tool** — `disable_expense_template` cobre o caso simples de "remove a academia". Quitação de `long_term_commitment` (PRD §5.1.3) também usa essa tool com warning específico — a complexidade de "limpeza de entries futuras" do `commitment` fica fora (PRD invariante "MVP simples").
- **Reconciliação manual** entre `bank_transaction` e `fixed_expense_entry` — feature 24 já cobre o automático; manual via tool ficaria útil mas é UX rara — pode aterrissar quando aparecer caso real.
- **Edição de `bank_transaction.description`** — só lemos no MVP. Caso de uso real é raro; correção de categoria já cobre o pain point principal.
- **Soft delete vs hard delete de entry pontual** — MVP não suporta delete de entries; só `disable_template`. Caso de erro de digitação de `add_one_shot_expense` fica para iteração futura.
- **Filtro por `subscription_subcategory`** em `list_expenses` ou `get_spend_by_category` — útil mas raro; cobertura via `get_pattern_insights` (feature 36) é mais alinhada.
- **Export CSV** — fora; tool `export_data` da feature 39 cobre genérico.
- **Cache de schemas Pydantic dos tools** — opcional/futuro; LangChain já cacheia bind_tools internamente.
