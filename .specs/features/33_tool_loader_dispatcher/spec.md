# Feature 33 — tool_loader_dispatcher

## Objetivo

Entregar o **orquestrador conversacional** do Polaris (PRD §5.6.1, tools.md §2): o componente que recebe uma mensagem do usuário, classifica em qual dos 6 grupos de tools a intenção pertence, carrega **apenas** as tools daquele grupo, deixa o LLM invocar 1+ tools até chegar na resposta, formata o resultado e o devolve ao Telegram. É a peça central da fase 1.4 e o destinatário das tools entregues nas features 34-39.

A entrega cobre:

1. **Estratégia 2-turn lazy loading** (tools.md §2). Turno 1 expõe ao LLM apenas as **6 meta-tools** (`route_to_expenses`, `route_to_cards`, `route_to_forecasts`, `route_to_alerts`, `route_to_analysis`, `route_to_system`) — o LLM escolhe 1 e o sistema carrega o subset correspondente para o Turno 2. Custo por turno: ~200 tokens (Turno 1) + 5-15 tools (Turno 2), independente do tamanho do catálogo total.
2. **Pulo direto pro Turno 2 com cache hit** (tools.md §2.4). Se `get_cached_group` da feature 41 retorna o grupo da última classificação ainda dentro do TTL, o orquestrador pula o Turno 1 — economiza uma chamada LLM.
3. **Plug-in pattern para grupos de tools** — `polaris/tools/registry.py` mantém `TOOL_GROUPS: dict[str, ToolGroup]` populado por features 34-39. Cada `ToolGroup` é dataclass com `name`, `meta_tool_description` (texto do meta-tool no Turno 1) e `get_tools(context)` (factory de LangChain tool objects do Turno 2). O `ToolContext` carrega dados do turno (`telegram_user_id`, `locale`, `now`) para tools que precisam de contexto por usuário, como `analysis.evaluate_purchase` (feature 38). Esta feature 33 entrega o **registry** + **6 stubs** (uma por grupo) que features posteriores preenchem.
4. **Loop de tool calling com retry** (tools.md §4). LLM invoca tool → tool retorna envelope `{ok, data | error}` → LLM consome e decide. Limite de **3 tentativas** por turno antes de desistir. Erros estruturados (`invalid_args | not_found | permission_denied | internal | external_dependency`) chegam ao LLM em prosa que ele consome para corrigir args.
5. **Confirmação de tools `write` destrutivas** (tools.md §5). `confirm: bool = False` default → tool retorna `permission_denied` com descrição. Orquestrador formata pergunta no chat (via i18n da feature 42), entra em `state=awaiting_confirmation`, retoma com `confirm=True` quando o usuário responde. Esta feature 33 entrega o **protocolo**; a discriminação por tool é responsabilidade de cada tool individual (features 34/35/37/39 marcam suas write destrutivas).
6. **Context window** alimentado pelo `find_active_recent_exchanges` da feature 40 (até 10 pares de exchanges, TTL 2h). Injetado como histórico no system prompt do orquestrador.
7. **Telemetria**: cada chamada LLM (Turno 1, Turno 2, retries) grava em `llm_usage` via wrapper da feature 12 (já existente), com `function_role = "orchestrator"`.
8. **Deadline e budget gate**: respeitados via wrapper LLM existente (features 13, 14). Orquestrador não tem deadline próprio (PRD §6.4 deadline 150s aplica a debate, não a chat normal); budget exceeded vira mensagem `"Atingi o teto de gasto..."` (chave `bot.budget_exceeded` do feature 42).
9. **Trigger de debate**: quando o LLM Turno 1 escolhe `route_to_analysis`, o sub-fluxo desse grupo (feature 38) dispara o protocolo de debate. Esta feature 33 garante apenas o roteamento; debate em si é responsabilidade da feature 38 (que depende de feature 65).
10. **Append do par exchange** ao final de cada turno bem-sucedido — `service.append_exchange(uid, user=raw_user_msg, bot=final_response)` da feature 40.

Decisões deliberadas:

- **Dispatcher não é um agente LLM** — é código que coordena chamadas. O LLM toma decisões via function calling; a orquestração (cache check, retry, error envelope, append exchange) é determinística em Python. Razão: PRD §5.6.1 fala "modelo interpreta intenção e executa via function calling"; a parte determinística não precisa de LLM.
- **`route_to_*` meta-tools são tools de verdade no schema do LLM**, não funções fictícias. Implementação: cada uma é tool LangChain que retorna `{"ok": True, "data": {"group": "expenses"}}` (etc.) — o LLM "chama" ela e o orquestrador detecta o grupo escolhido pelo nome da tool invocada. Vantagem: usa o mesmo mecanismo de tool calling do Turno 2; sem schema novo.
- **Sem cap de chamadas Turno 2 = ∞** — usa o **budget gate** (feature 13) como circuit breaker. Loop infinito de tool calling fura o budget e é cortado. Mais elegante que cap arbitrário; também alinha com tools.md §4 "limite de 3 tentativas por turno antes de desistir" — esse limite é por **erro de tool**, não por número total de chamadas.
- **Cap de 3 retries por erro de tool** (tools.md §4): se a mesma tool falhar 3 vezes seguidas com `invalid_args`, o orquestrador desiste, formata `t("bot.tool_failed", **error)` e termina o turno. Implementação: dict `retry_count_per_tool` no escopo do turno.
- **`run_orchestrator(message: str, telegram_user_id: int) -> str`** é a entry point pública, função coroutine. Bot handler chama isso. Retorna a string final pra mandar pro Telegram. Erros não-recuperáveis levantam exceções específicas (`OrchestratorError`); bot handler captura e formata mensagem amigável.
- **Streaming não está no MVP**. Orquestrador retorna a resposta completa após o LLM concluir. Stream-as-you-go fica para iteração futura quando o UX justificar.
- **System prompt é estático em inglês** (CLAUDE.md "Prompts do LLM em inglês"). Inclui:
  - Contexto: "you are Polaris, a personal finance assistant..."
  - Instruções de função calling: "always call exactly one route_to_* tool first; then operate within the chosen group"
  - Recent exchanges (se houver) como contexto
- **Resposta do LLM no Turno 2 vai pro `t()`**? **Não.** O LLM já devolve em prosa no idioma do usuário (LangChain detecta locale via context). Só **erros traduzíveis** (budget exceeded, ambiguidade, etc.) passam por `t()`. Caso o LLM responda em inglês quando o locale é pt-BR, mitigação é via system prompt: `"respond in {locale}"` injetado.
- **Locale resolvido via `LocaleConfigService.current_static()`** da feature 42. Injetado no system prompt como literal string (`"respond in pt-BR"`).
- **`find_active_state` decide o ramo do fluxo:**
  - `state == awaiting_confirmation` (e `flow.kind == "tool_confirmation"`) → consome a resposta do usuário, re-invoca a tool com `confirm=True`
  - `state == awaiting_debate_answer` → não é o fluxo desta feature; bot handler já roteia para debate (feature 62)
  - `state == awaiting_file_classification` → idem (já tratado por feature 25)
  - `state == idle` (ou nenhum) → fluxo normal: cache check → Turno 1 → Turno 2
- **Stub das 6 tool groups**. Esta feature 33 cria `polaris/tools/{expenses,cards,forecasts,alerts,analysis,system}.py` com `def get_tools(context: ToolContext | None = None) -> list` retornando `[]` e `META_TOOL_DESCRIPTION = "..."`. Features 34-39 preenchem o `get_tools(context)` com as tools reais. Grupos que não precisam de contexto podem ignorar o argumento; grupos que precisam de contexto por usuário (feature 38) usam `context.telegram_user_id`. **`route_to_*` meta-tools são definidas pela feature 33** (não por cada feature 34-39); a descrição vem do `META_TOOL_DESCRIPTION` do grupo correspondente.
- **Tools são registradas via `@tool`/`StructuredTool` do LangChain.** Single source of truth para schema (Pydantic) + função.
- **Persistência de exchanges no append**: `user_msg` é a string crua; `bot_response` é a string final retornada ao usuário. `function_calling_trace` (lista de tools chamadas + args + results) NÃO vai pro `recent_exchanges` (verboso demais para LLM context); fica em logs apenas.
- **Tool error envelope estandardizado** (`polaris/tools/envelope.py`): `Result.from_ok(data)`, `Result.from_fail(code, message, retry_hint=None)`. Cada tool retorna `Result`. Helper serializa para o JSON consumido pelo LLM.

Esta feature **não** entrega: tools individuais (34-39), debate (38 dispara, mas feature 62 é o motor), ingestão (feature 25 ainda dona dos `state=awaiting_file_classification`/`awaiting_confirmation` para fluxos de arquivo — esta feature 33 foca em `state=idle`-driven turn).

Destrava: features 34-39 (todas dependem do registry e do dispatcher), feature 44 (telegram_voice_handler injeta texto transcrito no orquestrador), feature 38 (`evaluate_purchase` da analysis chama o debate via dispatcher).

---

## Referência nos Specs

- CLAUDE.md: "Função calling + estratégia de carregamento por grupos"; "Tool group: lazy-loading de function calling — 6 grupos"; "DDD — controllers (`tools/`) chamam services"; "Pydantic v2 obrigatório"; "Toda chamada LLM passa pelo wrapper que checa budget e grava llm_usage"
- prd.md: [§5.6.1 Linguagem natural + function calling](../../prd.md#561-linguagem-natural--function-calling); [§5.6.5 Estado da conversa e continuidade](../../prd.md#565-estado-da-conversa-e-continuidade) (consumidor de `find_active_state`/`find_active_recent_exchanges`); [§7.5.9 Controle de orçamento de LLM](../../prd.md#759-controle-de-orçamento-de-llm) (budget gate ativo no orquestrador)
- tools.md: [§1 Princípios](../../tools.md#1-princípios); [§2 Estratégia de carregamento](../../tools.md#2-estratégia-de-carregamento--lazy-loading-por-grupos); [§3 Grupos](../../tools.md#3-grupos); [§4 Tratamento de erro](../../tools.md#4-tratamento-de-erro); [§5 Confirmação para tools write destrutivas](../../tools.md#5-confirmação-para-tools-write-destrutivas)
- schema.md: [`llm_usage`](../../schema.md#llm_usage) — telemetria via callback; [`conversation_session`](../../schema.md#conversation_session) — `state_payload` para confirmação pendente
- use_cases.md: §5 (todos os fluxos conversacionais cotidianos passam por esta feature)

---

## Arquivos Envolvidos

**Criar:**

- `polaris/tools/envelope.py`:
  - `class ResultCode(StrEnum)`: `invalid_args`, `not_found`, `permission_denied`, `internal`, `external_dependency`
  - `@dataclass(frozen=True) class Error`: `code: ResultCode`, `message: str`, `retry_hint: str | None = None`
  - `@dataclass(frozen=True) class Result`: `ok: bool`, `data: dict | None = None`, `error: Error | None = None`
    - `@classmethod from_ok(cls, data: dict) -> Result` (evita conflito com o atributo `ok`)
    - `@classmethod from_fail(cls, code: ResultCode, message: str, retry_hint: str | None = None) -> Result`
    - `def to_dict(self) -> dict` — serializa para o LLM em formato tools.md §4
- `polaris/tools/registry.py`:
  - `@dataclass(frozen=True) class ToolContext`: `telegram_user_id: int`, `locale: str`, `now: datetime`
  - `@dataclass class ToolGroup`: `name: str`, `meta_tool_description: str`, `get_tools: Callable[[ToolContext | None], list]` (factory para evitar import-time DB access e permitir contexto por turno)
  - `TOOL_GROUPS: dict[str, ToolGroup] = {}` (module-level)
  - `def register_group(group: ToolGroup) -> None`
  - `def get_group(name: str) -> ToolGroup | None`
  - `def all_group_names() -> list[str]` — retorna keys ordenadas
- `polaris/tools/expenses.py` (**stub**):
  - `META_TOOL_DESCRIPTION = "expenses, fixed monthly bills, transactions, spend by category, payments"`
  - `def get_tools(context: ToolContext | None = None) -> list: return []` — placeholder; feature 34 preenche
  - **Auto-register** ao import: `register_group(ToolGroup(name="expenses", meta_tool_description=..., get_tools=get_tools))`
- `polaris/tools/cards.py` (stub análogo)
- `polaris/tools/forecasts.py` (stub análogo)
- `polaris/tools/alerts.py` (stub análogo)
- `polaris/tools/analysis.py` (stub análogo)
- `polaris/tools/system.py` (stub análogo)
- `polaris/conversation/orchestrator.py`:
  - `def build_meta_tools(locale: str) -> list[BaseTool]` — gera as 6 `route_to_*` tools, cada uma retorna `{group: name}`
  - `class OrchestratorError(Exception)`: base
  - `class TooManyToolErrorsError(OrchestratorError)`
  - `class BudgetExceededInOrchestratorError(OrchestratorError)`
  - `async def run_orchestrator(message: str, telegram_user_id: int, *, now: datetime | None = None) -> str`
- `polaris/conversation/_orchestrator_helpers.py` (privado):
  - `def build_system_prompt(locale: str, recent_exchanges: list[Exchange]) -> str`
  - `def render_tool_error(envelope: dict, locale: str) -> str` — para mensagem amigável quando esgotar retries
- `tests/unit/conversation/test_envelope.py` — Result.from_ok/from_fail/to_dict
- `tests/unit/conversation/test_registry.py` — register/get/all_group_names
- `tests/unit/conversation/test_orchestrator_helpers.py` — build_system_prompt, render_tool_error
- `tests/integration/conversation/test_orchestrator_smoke.py`:
  - Caminho feliz: mensagem → cache vazio → Turno 1 (mocked LLM picks `route_to_expenses`) → Turno 2 (LLM calls dummy tool with valid args, returns `Result.from_ok`) → resposta final
  - Cache hit: state_payload tem tool_group válido → pula Turno 1 → vai direto Turno 2
  - Tool error retry: tool falha 1x com `invalid_args` → LLM corrige → 2ª chamada ok → resposta
  - Tool error exhaustion: tool falha 3x → orquestrador desiste com mensagem `bot.tool_failed`
  - Budget exceeded: `LLMBudgetExceededError` no Turno 1 → orquestrador retorna `t("bot.budget_exceeded", ...)`
  - Append exchange ao final: `recent_exchanges` ganha 1 par
- `tests/integration/conversation/test_orchestrator_routes.py`:
  - Cada um dos 6 `route_to_*` é detectado e dispara `get_tools()` do grupo correto

**Modificar:**

- `polaris/tools/__init__.py`:
  - Importar os 6 módulos de grupo (efeito colateral de auto-register no `TOOL_GROUPS`)
  - Re-exportar `Result`, `ResultCode`, `Error`, `ToolGroup`, `register_group`, `get_group`, `all_group_names`
- `polaris/conversation/__init__.py`:
  - Re-exportar `run_orchestrator`, `OrchestratorError`
- `polaris/llm/factory.py` (ou onde mora `get_llm`):
  - Garantir que `get_llm("orchestrator")` é chamável (`function_role="orchestrator"`)
- `polaris/bot/handlers/__init__.py` ou `polaris/bot/handlers/text_handler.py`:
  - **Substituir** o legacy text echo (notes.md feature 25) por uma chamada a `await run_orchestrator(message_text, uid)` quando `state == idle` na sessão. Quando `state != idle` E o estado é de fluxo de ingestão (`awaiting_confirmation` da feature 25, `awaiting_file_classification`), continuar no fluxo legacy. Quando `state == awaiting_confirmation` E `flow.kind == "tool_confirmation"` (introduzido por esta feature), o orquestrador também trata.
  - Discriminação fina: olhar `state_payload.flow` ou `state_payload.kind`. Convenção: feature 25 grava `{"flow": "delta_ambiguous", ...}`; feature 33 grava `{"kind": "tool_confirmation", "tool": "...", "args": {...}}`. Disjunção via chave nominal.

**Não modificar:**

- `polaris/conversation/service.py`, `polaris/conversation/tool_group_cache.py` — features 40 e 41 já entregaram a base
- Catálogos i18n da feature 42 — esta feature usa `t()` mas não adiciona chaves novas além das já planejadas em feature 42 (ex.: `bot.tool_failed`, `bot.budget_exceeded`)

---

## Critérios de Aceitação

**Envelope `Result`**

- [ ] `Result.from_ok({"x": 1})` produz `{ok: True, data: {"x": 1}, error: None}`
- [ ] `Result.from_fail(ResultCode.invalid_args, "bad date", retry_hint="use YYYY-MM-DD")` produz `{ok: False, error: {code: "invalid_args", message: "bad date", retry_hint: "use YYYY-MM-DD"}, data: None}`
- [ ] `Result.to_dict()` segue o schema de tools.md §4 (chaves `ok`, `data`, `error`); `error` ausente quando `ok=True`; `data` ausente quando `ok=False`
- [ ] `ResultCode` tem exatamente 5 valores listados em tools.md §4

**Registry**

- [ ] `register_group(ToolGroup(...))` adiciona a `TOOL_GROUPS`
- [ ] `register_group` com nome duplicado **levanta** `ValueError` — força disjunção
- [ ] `get_group("expenses")` retorna a `ToolGroup` registrada; `get_group("unknown")` retorna `None`
- [ ] `all_group_names()` retorna 6 nomes (após auto-register dos 6 stubs) na ordem alfabética
- [ ] `ToolContext` é criado por turno com `telegram_user_id`, `locale` e `now`; o orquestrador passa esse contexto ao `ToolGroup.get_tools(context)` no Turno 2

**Stubs dos 6 grupos**

- [ ] Cada `polaris/tools/<grupo>.py` define `META_TOOL_DESCRIPTION` (string não vazia, em inglês) e `def get_tools(context: ToolContext | None = None) -> list: return []`
- [ ] Cada um auto-registra no import (efeito colateral)
- [ ] Importar `polaris.tools` carrega todos os 6 — `len(TOOL_GROUPS) == 6` após import

**Meta-tools `route_to_*`**

- [ ] `build_meta_tools(locale)` retorna lista com 6 ferramentas LangChain — uma por grupo
- [ ] Cada meta-tool tem `name="route_to_<grupo>"`, `description=META_TOOL_DESCRIPTION` do grupo
- [ ] Quando invocada pelo LLM, retorna `{"ok": True, "data": {"group": "<grupo>"}}` — orquestrador detecta o nome
- [ ] Schema de input vazio (sem args) — meta-tool é só sinalizadora

**Orquestrador `run_orchestrator`**

- [ ] **Cache hit**: `get_cached_group(uid)` retorna `"expenses"` E não expirou → pula Turno 1; carrega tools de expenses; chama LLM com prompt + tools de expenses + recent_exchanges
- [ ] **Cache miss**: chama LLM com meta-tools (Turno 1); LLM invoca `route_to_<grupo>`; orquestrador captura grupo escolhido, chama `set_cached_group`, carrega tools, dispara Turno 2
- [ ] **Contexto das tools**: antes de carregar tools do grupo, cria `ToolContext(telegram_user_id=uid, locale=locale, now=effective_now)` e chama `group.get_tools(context)`. Não usar globals/thread-local para propagar usuário.
- [ ] **Tool error retry**: ferramenta retorna `Result.from_fail(invalid_args, ...)` → orquestrador feeds o envelope ao LLM; LLM corrige args; até 3 tentativas por **mesma tool**
- [ ] **Tool error exhaustion**: 3 falhas seguidas da mesma tool → levanta `TooManyToolErrorsError` E retorna mensagem `t("bot.tool_failed", tool=<name>, code=<code>, message=<error.message>)`
- [ ] **Budget exceeded**: wrapper LLM levanta `BudgetExceededError` (feature 13) → orquestrador captura E retorna `t("bot.budget_exceeded", spent=..., limit=...)`. Não levanta para o caller — sucesso de UX é mensagem amigável
- [ ] **Append exchange**: ao final do turno bem-sucedido, chama `service.append_exchange(uid, user=message, bot=final_response, now=now)`
- [ ] **`function_role="orchestrator"`** em todas as chamadas LLM (Turno 1 e Turno 2) — verificar via tabela `llm_usage` que cada turno gera linha com esse role
- [ ] **Locale**: orquestrador resolve via `LocaleConfigService.current_static()`; injeta `"respond in {locale}"` no system prompt
- [ ] **Recent exchanges**: até 10 pares injetados no system prompt como histórico (formato: `"user: ...\nbot: ..."` por linha); `find_active_recent_exchanges` filtra TTL de 2h
- [ ] **State idle no início**: orquestrador opera apenas quando `state=idle` ou `state=awaiting_confirmation` com `kind=tool_confirmation`. Outros estados ficam fora da rota deste handler (já tratados por feature 25 / 62)

**Confirmação de tool destrutiva**

- [ ] Quando uma tool retorna `Result.from_fail(permission_denied, ...)`, orquestrador grava em `state_payload`: `{"kind": "tool_confirmation", "tool": <name>, "args": <args>, "description": <error.message>}` via `service.set_state(awaiting_confirmation, payload=...)` E retorna mensagem perguntando se confirma (via `t("bot.confirm_tool", description=...)`)
- [ ] Próximo turno do usuário (resposta `sim`/`não`/`yes`/`no`): orquestrador olha `state == awaiting_confirmation` + `kind == tool_confirmation`, parsea resposta, se afirmativa chama tool de novo com `confirm=True`, se negativa cancela e reseta para idle
- [ ] Mensagem de cancelamento usa `t("bot.tool_cancelled")`

**Tests (unit)**

- [ ] `test_result_ok`
- [ ] `test_result_fail_with_retry_hint`
- [ ] `test_result_to_dict_shape`
- [ ] `test_result_code_has_five_values`
- [ ] `test_register_group_appends`
- [ ] `test_register_group_rejects_duplicate`
- [ ] `test_get_group_unknown_returns_none`
- [ ] `test_all_group_names_returns_sorted_six`
- [ ] `test_build_system_prompt_includes_locale`
- [ ] `test_build_system_prompt_includes_recent_exchanges`
- [ ] `test_build_system_prompt_omits_recent_when_empty`
- [ ] `test_render_tool_error_uses_t_for_locale`

**Tests (integration)**

- [ ] `test_orchestrator_happy_path_cache_miss` — mock LLM Turno 1 escolhe `route_to_expenses`; mock Turno 2 LLM chama `dummy_expenses_tool` com args válidos; tool retorna `Result.from_ok`; resposta final volta
- [ ] `test_orchestrator_cache_hit_skips_turn1` — pré-popular cache; assert que LLM mock só é chamado 1x (Turno 2)
- [ ] `test_orchestrator_retries_tool_error` — tool retorna `invalid_args` em call 1, `ok` em call 2 → 2 chamadas LLM no Turno 2 + 0 retries falhos
- [ ] `test_orchestrator_exhausts_retries` — tool falha 3x → orquestrador retorna mensagem com `t("bot.tool_failed", ...)`; total de 3 chamadas LLM no Turno 2
- [ ] `test_orchestrator_budget_exceeded_returns_friendly` — wrapper LLM levanta `BudgetExceededError` → resposta com `t("bot.budget_exceeded", ...)`
- [ ] `test_orchestrator_appends_exchange_after_turn` — após retorno, `recent_exchanges` ganha 1 par com `user=message` e `bot=response`
- [ ] `test_orchestrator_records_llm_usage` — `function_role="orchestrator"` em todas linhas de `llm_usage` do turno
- [ ] `test_orchestrator_writes_destructive_requests_confirmation` — tool com `confirm=False` retorna `permission_denied`; orquestrador grava `state=awaiting_confirmation` E retorna pergunta
- [ ] `test_orchestrator_resumes_after_confirmation` — segundo turno do mesmo uid, mensagem `"sim"`, state era `awaiting_confirmation` → re-invoca tool com `confirm=True`
- [ ] `test_orchestrator_cancels_on_negative_confirmation` — segundo turno `"não"` → reset to idle, mensagem `bot.tool_cancelled`
- [ ] `test_each_route_to_dispatches_correct_group` — 6 cenários paramétricos, um por grupo
- [ ] `pytest tests/integration/bot tests/integration/conversation` passa

**Convenções**

- [ ] Code em inglês; mensagens visíveis ao usuário via `t()` (i18n da feature 42)
- [ ] System prompt em inglês
- [ ] `loguru` em todos os logs; sem `print`
- [ ] LLM via wrapper (`get_llm("orchestrator")`); nunca chamar provider direto
- [ ] Pydantic v2 (BaseModel) em qualquer schema novo
- [ ] Sem migration de schema
- [ ] `pytest` (suíte completa) passa
- [ ] `ruff check polaris tests` passa

---

## Fora do Escopo

- **Tools individuais** dos 6 grupos — features [`34_tools_expenses`](../34_tools_expenses/spec.md), [`35_tools_cards`](../35_tools_cards/spec.md), [`36_tools_forecasts`](../36_tools_forecasts/spec.md), [`37_tools_alerts`](../37_tools_alerts/spec.md), [`38_tools_analysis`](../38_tools_analysis/spec.md), [`39_tools_system`](../39_tools_system/spec.md). Esta feature 33 entrega só os stubs (`get_tools(context) -> []`).
- **Debate multi-agente** — bloco 1.7. Feature 38 (`tools_analysis`) é o trigger; o motor é feature 62 (`debate_checkpointer`) + restante do bloco.
- **Áudio (STT)** — bloco 1.5. Feature 44 injeta texto transcrito como mensagem normal — nesse ponto o orquestrador roda igual ao texto.
- **Streaming de resposta** — out of MVP; resposta completa após tool calls.
- **Cache de schema das tools (token reuse cross-turn)** — não cita PRD; pode aterrissar quando provider suportar prompt caching.
- **Multi-turn debate**: o usuário responde uma pergunta de debate paused — esse fluxo é responsabilidade da feature 61 (`need_info_aggregation`)/62; não passa pelo `run_orchestrator` desta feature.
- **Trace persistente das tool calls** (debug/audit). Logs da loguru cobrem; persistir em DB seria over-engineering MVP.
- **Cap absoluto de chamadas Turno 2** — uso de budget gate como circuit breaker. Adicionar cap fixo se observado loop em produção.
- **System prompt customizável por usuário** — single-user MVP, prompt fixo. Multi-tenant abriria essa porta.
- **Tools assíncronas paralelas** — LangChain suporta; MVP serializa para simplicidade. Pode aterrissar se latência justificar.
- **Notificação ao usuário de cancelamento por TTL** durante Turno 2 — coberto pelo cleanup job (feature 51) que olha `awaiting_confirmation`.
