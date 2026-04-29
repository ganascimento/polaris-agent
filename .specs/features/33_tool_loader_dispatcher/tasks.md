# Tasks — Feature 33: tool_loader_dispatcher

## Antes de Começar

Leia antes de escrever qualquer linha:

- `.specs/features/33_tool_loader_dispatcher/spec.md`
- `CLAUDE.md`:
  - "Tool group: lazy-loading de function calling — 6 grupos"; "Cache do grupo de tools"
  - "DDD — controllers chamam services"
  - "Toda chamada LLM passa pelo wrapper" (features 12, 13, 14)
  - "Pydantic v2 obrigatório"
- `.specs/prd.md` [§5.6.1](../../prd.md#561-linguagem-natural--function-calling), [§5.6.5](../../prd.md#565-estado-da-conversa-e-continuidade), [§7.5.9](../../prd.md#759-controle-de-orçamento-de-llm)
- `.specs/tools.md` (inteira — princípios, estratégia 2-turn, grupos, error handling, confirmação)
- `.specs/features/40_conversation_session_state/spec.md`, `.specs/features/41_tool_group_cache/spec.md`, `.specs/features/42_i18n_locale/spec.md`
- `polaris/llm/factory.py` — `get_llm()` wrapper
- `polaris/llm/budget.py` (ou onde mora `BudgetExceededError`)
- `polaris/llm/structured.py` (helper de structured output retry — feature 14)
- `polaris/conversation/__init__.py`, `polaris/conversation/service.py`, `polaris/conversation/tool_group_cache.py`
- `polaris/i18n/translator.py` — `t()` API
- `polaris/i18n/service.py` — `LocaleConfigService.current_static()`
- `polaris/bot/handlers/__init__.py` — handler ordering atual (feature 25)
- LangChain docs: `StructuredTool.from_function`, `ChatModel.bind_tools`, `tool_calls` no AIMessage

Não ler:

- Specs de features 34-39 (consumidoras dos stubs)
- Specs do debate (bloco 1.7)

---

## Plano de Execução

TDD aplica — orquestrador tem ramificações lógicas (cache hit, retry, budget, confirmation), envelope estruturado, registry, integração com bot handlers.

- **Grupo 1 — testes** (sequencial, **pausa para aprovação**): unit do envelope/registry/helpers + integration do orquestrador com LLM mockado.
- **Grupo 2 — envelope + registry + stubs dos 6 grupos** (paralelo com 3): código sem dep em LLM. Pode merger primeiro.
- **Grupo 3 — orquestrador + helpers** (sequencial após 2): orquestrador depende dos imports do registry; testes integration usam stubs do grupo 2.
- **Grupo 4 — wiring no bot handler** (sequencial após 3): substitui legacy text echo por `run_orchestrator`.

---

### Grupo 1 — Testes (um agente)

**Tarefa:** escrever testes — sem implementar.

1. Estrutura:
   - `tests/unit/conversation/test_envelope.py`
   - `tests/unit/conversation/test_registry.py`
   - `tests/unit/conversation/test_orchestrator_helpers.py`
   - `tests/integration/conversation/test_orchestrator_smoke.py` — caminho feliz, cache hit, retry, exhaustion, budget, append exchange
   - `tests/integration/conversation/test_orchestrator_routes.py` — 6 paramétricos
   - `tests/integration/conversation/test_orchestrator_confirmation.py` — protocolo de tool destrutiva

2. Cobertura conforme spec.md "Tests (unit)" e "Tests (integration)". Pontos específicos:
   - **LLM mock via respx** (CLAUDE.md "Testes — `respx` strict mode"). Mock retorna `AIMessage` com `tool_calls = [{"name": "route_to_expenses", "args": {}, "id": "..."}]` no Turno 1; no Turno 2 mock retorna outra `AIMessage` com tool calls do grupo
   - **Dummy tool no stub de `expenses`** — adicionar em `polaris/tools/expenses.py` uma `dummy_tool` que sempre retorna `Result.from_ok({"echo": ...})` **APENAS quando chamada com env var `POLARIS_TOOL_TESTING=true`** ou via test fixture override; alternativa preferida: feature 33 só testa registry vazio, e tests integration injetam tools via `register_group` em fixture (não polui o stub real)
   - **Para test_orchestrator_records_llm_usage**: assertar que após o turno, `SELECT COUNT(*) FROM llm_usage WHERE function_role='orchestrator'` retorna 2 (Turno 1 + Turno 2) ou 1 (cache hit)
   - **Confirmação test**: 1º turno usuário pede ação destrutiva → tool retorna `permission_denied` → `state=awaiting_confirmation`. 2º turno `"sim"` → `state=idle`, tool re-invocada com `confirm=True`. 3º cenário (cancela): 2º turno `"não"` → `state=idle`, mensagem cancellation
   - **Mock `LocaleConfigService.current_static()`** retornando `"pt-BR"` na fixture autouse; ou popular `locale_config` antes do teste
   - **Cache hit**: pré-popular `state_payload={"tool_group": "expenses", "classified_at": "..."}` via `set_cached_group(service, uid, "expenses", now=now)` antes do `run_orchestrator`. Assert que mock LLM Turno 1 não é chamado (apenas 1 chamada LLM total)

3. **Parar após criar testes.** Aguardar aprovação.

---

### Grupo 2 — Envelope + Registry + Stubs (um agente, paralelo com 3, após aprovação)

**Tarefa:** entregar `polaris/tools/envelope.py`, `polaris/tools/registry.py` e os 6 stubs.

1. Criar `polaris/tools/envelope.py`:
   ```python
   from dataclasses import asdict, dataclass
   from enum import StrEnum


   class ResultCode(StrEnum):
       invalid_args = "invalid_args"
       not_found = "not_found"
       permission_denied = "permission_denied"
       internal = "internal"
       external_dependency = "external_dependency"


   @dataclass(frozen=True)
   class Error:
       code: ResultCode
       message: str
       retry_hint: str | None = None


   @dataclass(frozen=True)
   class Result:
       ok: bool
       data: dict | None = None
       error: Error | None = None

       @classmethod
       def from_ok(cls, data: dict) -> "Result":
           return cls(ok=True, data=data)

       @classmethod
       def from_fail(
           cls, code: ResultCode, message: str, retry_hint: str | None = None
       ) -> "Result":
           return cls(ok=False, error=Error(code=code, message=message, retry_hint=retry_hint))

       def to_dict(self) -> dict:
           if self.ok:
               return {"ok": True, "data": self.data or {}}
           assert self.error is not None
           error_dict = {"code": self.error.code.value, "message": self.error.message}
           if self.error.retry_hint:
               error_dict["retry_hint"] = self.error.retry_hint
           return {"ok": False, "error": error_dict}
   ```
   Métodos `from_ok`/`from_fail` (não `ok`/`fail` puros, evita conflito com atributo `ok`).

2. Criar `polaris/tools/registry.py`:
   ```python
   from collections.abc import Callable
   from dataclasses import dataclass
   from datetime import datetime


   @dataclass(frozen=True)
   class ToolContext:
       telegram_user_id: int
       locale: str
       now: datetime


   @dataclass
   class ToolGroup:
       name: str
       meta_tool_description: str
       get_tools: Callable[[ToolContext | None], list]


   TOOL_GROUPS: dict[str, ToolGroup] = {}


   def register_group(group: ToolGroup) -> None:
       if group.name in TOOL_GROUPS:
           raise ValueError(f"tool group already registered: {group.name!r}")
       TOOL_GROUPS[group.name] = group


   def get_group(name: str) -> ToolGroup | None:
       return TOOL_GROUPS.get(name)


   def all_group_names() -> list[str]:
       return sorted(TOOL_GROUPS.keys())
   ```

3. Criar 6 stubs com auto-register. Exemplo `polaris/tools/expenses.py`:
   ```python
   from polaris.tools.registry import ToolContext, ToolGroup, register_group


   META_TOOL_DESCRIPTION = (
       "expenses, fixed monthly bills (templates and entries), bank transactions, "
       "spend by category, mark as paid, correct categorisation"
   )


   def get_tools(context: ToolContext | None = None) -> list:
       # Feature 34 will populate this list.
       return []


   register_group(
       ToolGroup(
           name="expenses",
           meta_tool_description=META_TOOL_DESCRIPTION,
           get_tools=get_tools,
       )
   )
   ```
   Repetir para `cards.py`, `forecasts.py`, `alerts.py`, `analysis.py`, `system.py` com descrições alinhadas com tools.md §3:
   - cards: `"credit cards, invoices, installment purchases"`
   - forecasts: `"month-end balance forecast, freed credit card slots, spending pattern insights"`
   - alerts: `"list/enable/disable alerts, adjust thresholds, recent triggers"`
   - analysis: `"financial decision evaluation via multi-agent debate"`
   - system: `"locale, LLM config, market rates, system status, costs"`

4. Modificar `polaris/tools/__init__.py`:
   ```python
   # Side-effect import to populate TOOL_GROUPS registry.
   from polaris.tools import alerts, analysis, cards, expenses, forecasts, system  # noqa: F401
   from polaris.tools.envelope import Error, Result, ResultCode
   from polaris.tools.registry import (
       TOOL_GROUPS,
       ToolContext,
       ToolGroup,
       all_group_names,
       get_group,
       register_group,
   )

   __all__ = [
       "Error",
       "Result",
       "ResultCode",
       "TOOL_GROUPS",
       "ToolContext",
       "ToolGroup",
       "all_group_names",
       "get_group",
       "register_group",
   ]
   ```

5. Validar:
   - `pytest tests/unit/conversation/test_envelope.py tests/unit/conversation/test_registry.py -v` passa

---

### Grupo 3 — Orquestrador + helpers (um agente, sequencial após 2 + aprovação)

**Tarefa:** entregar o orquestrador completo.

1. Criar `polaris/conversation/_orchestrator_helpers.py`:
   ```python
   from polaris.conversation.domain.conversation_session import Exchange
   from polaris.i18n.translator import t


   def build_system_prompt(locale: str, recent_exchanges: list[Exchange]) -> str:
       header = (
           "You are Polaris, a personal finance assistant. The user interacts via Telegram. "
           f"Respond in {locale}. Always classify the intent first by calling exactly one "
           "route_to_<group> tool; then operate within the chosen group."
       )
       if not recent_exchanges:
           return header
       history_lines = []
       for ex in recent_exchanges[-10:]:
           history_lines.append(f"user: {ex.user}")
           history_lines.append(f"bot: {ex.bot}")
       history = "\n".join(history_lines)
       return f"{header}\n\nRecent conversation:\n{history}"


   def render_tool_failed(tool_name: str, code: str, message: str, locale: str) -> str:
       return t("bot.tool_failed", locale=locale, tool=tool_name, code=code, message=message)


   def render_budget_exceeded(spent: str, limit: str, locale: str) -> str:
       return t("bot.budget_exceeded", locale=locale, spent=spent, limit=limit)
   ```

2. Criar `polaris/conversation/orchestrator.py`. Estrutura essencial:
   ```python
   import asyncio
   from datetime import UTC, datetime
   from typing import Any

   from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
   from langchain_core.tools import StructuredTool
   from loguru import logger
   from pydantic import BaseModel

   from polaris.conversation._orchestrator_helpers import (
       build_system_prompt,
       render_budget_exceeded,
       render_tool_failed,
   )
   from polaris.conversation.service import ConversationSessionService
   from polaris.conversation.tool_group_cache import (
       VALID_TOOL_GROUPS,
       clear_cached_group,
       get_cached_group,
       set_cached_group,
   )
   from polaris.db.engine import get_session
   from polaris.db.enums import ConversationState
   from polaris.i18n.service import LocaleConfigService
   from polaris.i18n.translator import t
   from polaris.llm.budget import BudgetExceededError  # confirmar nome real
   from polaris.llm.factory import get_llm
   from polaris.tools.envelope import Result, ResultCode
   from polaris.tools.registry import get_group


   MAX_RETRIES_PER_TOOL = 3


   class OrchestratorError(Exception):
       pass


   class TooManyToolErrorsError(OrchestratorError):
       pass


   class BudgetExceededInOrchestratorError(OrchestratorError):
       pass


   class _RouteArgs(BaseModel):
       pass


   def _build_route_tool(group_name: str, description: str) -> StructuredTool:
       def _route(**kwargs: Any) -> dict:
           return {"ok": True, "data": {"group": group_name}}

       return StructuredTool.from_function(
           name=f"route_to_{group_name}",
           description=description,
           func=_route,
           args_schema=_RouteArgs,
       )


   def build_meta_tools() -> list[StructuredTool]:
       from polaris.tools.registry import TOOL_GROUPS

       return [
           _build_route_tool(g.name, g.meta_tool_description)
           for g in sorted(TOOL_GROUPS.values(), key=lambda x: x.name)
       ]


   async def run_orchestrator(
       message: str,
       telegram_user_id: int,
       *,
       now: datetime | None = None,
   ) -> str:
       effective_now = now or datetime.now(UTC)
       locale = LocaleConfigService.current_static()
       try:
           with get_session() as session:
               try:
                   service = ConversationSessionService(session)
                   recent = service.find_active_recent_exchanges(
                       telegram_user_id, now=effective_now
                   )
                   active_state = service.find_active_state(
                       telegram_user_id, now=effective_now
                   )
                   if (
                       active_state is not None
                       and active_state.state == ConversationState.awaiting_confirmation
                       and active_state.state_payload
                       and active_state.state_payload.get("kind") == "tool_confirmation"
                   ):
                       response = await _resume_confirmation(
                           service, telegram_user_id, active_state, message,
                           locale, recent, effective_now,
                       )
                   else:
                       cached = get_cached_group(service, telegram_user_id, now=effective_now)
                       if cached is None:
                           cached = await _classify_group(message, locale, recent)
                           set_cached_group(
                               service, telegram_user_id, cached, now=effective_now
                           )
                       response = await _execute_in_group(
                           cached, service, telegram_user_id, message,
                           locale, recent, effective_now,
                       )
                   service.append_exchange(
                       telegram_user_id, user=message, bot=response, now=effective_now
                   )
                   session.commit()
                   return response
               except BudgetExceededError as exc:
                   session.rollback()
                   logger.warning("orchestrator: budget exceeded: {}", exc)
                   return render_budget_exceeded(str(exc.spent), str(exc.limit), locale)
               except Exception:
                   session.rollback()
                   raise
       except Exception:
           logger.exception("orchestrator: unexpected failure for uid={}", telegram_user_id)
           return t("bot.internal_error", locale=locale)
   ```

3. Implementar helpers privados:
   - `async def _classify_group(message: str, locale: str, recent: list[Exchange]) -> str`:
     - `llm = get_llm("orchestrator").bind_tools(build_meta_tools())`
     - `result = await llm.ainvoke([SystemMessage(content=build_system_prompt(locale, recent)), HumanMessage(content=message)])`
     - se `result.tool_calls`: pegar o primeiro com `name.startswith("route_to_")`, extrair `name.removeprefix("route_to_")`, validar contra `VALID_TOOL_GROUPS`
     - se nenhum tool call: fallback para grupo `system` (heurística defensiva) + log warning
   - `async def _execute_in_group(group_name, service, uid, message, locale, recent, now) -> str`:
     - cria `context = ToolContext(telegram_user_id=uid, locale=locale, now=now)` e carrega `tools = get_group(group_name).get_tools(context)`
     - **não** usar globals/thread-local para `telegram_user_id`; grupos context-aware (feature 38) dependem desse contrato
     - **se `tools == []` (stubs ainda sem implementação)**: retorna `t("bot.group_not_implemented", locale=locale, group=group_name)` — exit graceful (vai tirar quando features 34-39 chegarem)
     - prepara mensagens iniciais; loop while True chamando `llm.bind_tools(tools).ainvoke(messages)` e processando `tool_calls` retornados; cada call: lookup tool por nome em `tools`, invocar, gerar `ToolMessage(content=json.dumps(envelope))`, append; quando LLM responde sem tool_calls, retornar `result.content` (string)
      - retry tracking: `dict[str, int]` por nome de tool; se `Result.from_fail` então incrementa, se `>= MAX_RETRIES_PER_TOOL` então retorna `render_tool_failed(...)`
     - **se tool retorna `permission_denied`**: persiste `state=awaiting_confirmation`, `payload={kind: tool_confirmation, tool: name, args: original_args, description: error.message}`, retorna pergunta de confirmação `t("bot.confirm_tool", description=...)` E não continua o loop

   - `async def _resume_confirmation(service, uid, active_state, message, locale, recent, now) -> str`:
     - parsea resposta: yes/no/sim/não/ok/cancela
     - se afirmativa: lookup tool name em `state_payload.tool`, encontra a tool no grupo correspondente, re-invoca com `**args, confirm=True`; reseta state para idle; retorna mensagem de sucesso (ou repassa `Result.data` formatado)
     - se negativa: `service.reset_to_idle(uid, now)`, retorna `t("bot.tool_cancelled", locale=locale)`
     - se ambígua: `t("bot.confirm_yes_or_no", locale=locale)` sem mudar state

4. Modificar `polaris/conversation/__init__.py`:
   - Re-exportar `run_orchestrator`, `OrchestratorError`, `TooManyToolErrorsError`, `BudgetExceededInOrchestratorError`

5. Validar:
   - `pytest tests/integration/conversation/test_orchestrator_smoke.py tests/integration/conversation/test_orchestrator_routes.py tests/integration/conversation/test_orchestrator_confirmation.py -v` passa

---

### Grupo 4 — Wiring no bot handler (um agente, sequencial após 3)

**Tarefa:** substituir o legacy text echo por `run_orchestrator`.

1. Inspecionar `polaris/bot/handlers/__init__.py` — entender ordering atual e o legacy text echo (registrado depois de Document.ALL e CallbackQuery, conforme notes.md feature 25).

2. Criar `polaris/bot/handlers/text_handler.py` (ou modificar onde mora o legacy):
   ```python
   from telegram import Update
   from telegram.ext import ContextTypes

   from polaris.conversation.orchestrator import run_orchestrator
   from polaris.db.engine import get_session
   from polaris.db.models.conversation_session import ConversationSessionModel
   from polaris.db.enums import ConversationState


   async def handle_text(update: Update, _context: ContextTypes.DEFAULT_TYPE) -> None:
       message = update.effective_message
       user = update.effective_user
       if message is None or user is None or message.text is None:
           return
       # Skip if state is owned by feature 25's ingestion flows.
       with get_session() as session:
           row = session.get(ConversationSessionModel, user.id)
           if row is not None and row.state in {
               ConversationState.awaiting_file_classification,
               # awaiting_confirmation can be either feature 25 (ingestion)
               # or feature 33 (tool_confirmation). Disambiguate by payload kind.
           }:
               return  # leave it to feature 25 handler
           if row is not None and row.state == ConversationState.awaiting_confirmation:
               kind = (row.state_payload or {}).get("kind")
               if kind in {"delta_ambiguous", "card_resolution", "invoice_ambiguous", "statement_ambiguous"}:
                   return  # feature 25 handler covers these
       response = await run_orchestrator(message.text, user.id)
       await message.reply_text(response)
   ```
   Nota: o handler de feature 25 (callback_handler / file_handler) já cobre seus payloads via `state_payload.flow`. Esta feature 33 olha `state_payload.kind` (chave nominal disjunta).

3. Modificar `polaris/bot/handlers/__init__.py`:
   - Substituir o legacy text echo (`TEXT & ~COMMAND`) pelo `handle_text` novo
   - Manter ordering: Document.ALL primeiro, CallbackQuery, depois TEXT
   - Filtrar `TEXT & ~COMMAND` (preserva exclusão de comandos)

4. Verificar chaves no catálogo i18n entregue pela feature 42:
   - `bot.tool_failed`
   - `bot.budget_exceeded`
   - `bot.confirm_tool`
   - `bot.confirm_yes_or_no`
   - `bot.tool_cancelled`
   - `bot.internal_error`
   - `bot.group_not_implemented`

5. Validar:
   - `pytest tests/integration/bot tests/integration/conversation -v` passa
   - Manualmente revisar que nenhum handler de feature 25 perdeu cobertura
   - `pytest` (suíte completa) passa
   - `ruff check polaris tests` passa

**Convenções obrigatórias:**

- Code em inglês; mensagens UX via `t()`
- LLM **sempre** via `get_llm("orchestrator")` — features 12 (telemetry) e 13 (budget gate) já cabeadas pelo wrapper
- `loguru` em logs; sem `print`
- Pydantic v2 em qualquer schema novo
- Sem migration de schema
- Service não comita; `run_orchestrator` (entrypoint) comita

---

## Condição de Conclusão

- Todos os critérios de aceitação do `spec.md` satisfeitos
- `pytest tests/unit/conversation tests/integration/conversation tests/integration/bot tests/integration/db` passa
- `pytest` (suíte completa) passa
- `ruff check polaris tests` passa
- Atualizar `.specs/state.md`: `33_tool_loader_dispatcher` → `concluida`
- Registrar em `.specs/notes.md`:
  - **Feature 33 — orquestrador `polaris/conversation/orchestrator.py`** entrega o `run_orchestrator(message, uid)` que coordena cache check + Turno 1 (meta-tools) + Turno 2 (tools do grupo) + retry + confirmação. Bot handler legacy substituído por `handle_text` que delega ao orquestrador quando `state == idle` ou `state == awaiting_confirmation` com `kind == "tool_confirmation"`.
  - **`route_to_*` meta-tools são `StructuredTool` LangChain** com schema vazio; o LLM "chama" e o orchestrator detecta o nome (`name.removeprefix("route_to_")`). Sem schema novo nem prompt engineering específico.
  - **Stubs dos 6 grupos** (`polaris/tools/{expenses,cards,forecasts,alerts,analysis,system}.py`) auto-registram no `TOOL_GROUPS`. Cada `get_tools(context) -> []` é placeholder que features 34-39 preenchem. **Onde aplicar:** features 34-39 modificam o `get_tools(context)` do seu próprio módulo; orchestrator não muda.
  - **`ToolContext` por turno** (`telegram_user_id`, `locale`, `now`) é passado pelo orchestrator ao carregar `ToolGroup.get_tools(context)`. Isso evita globals/thread-local e destrava grupos context-aware como `analysis` (feature 38).
  - **`Result` envelope estandardizado** em `polaris.tools.envelope` — `Result.from_ok(data)` / `Result.from_fail(code, message, retry_hint)` / `to_dict()`. **Onde aplicar:** toda tool das features 34-39 retorna `Result`; LangChain serializa via `to_dict()`.
  - **Cap de 3 retries por tool** dentro do mesmo turno (tools.md §4). Tracking via dict no escopo do turno; ao estourar, mensagem `bot.tool_failed` e turno termina.
  - **Confirmação para tools destrutivas** segue protocolo: tool retorna `permission_denied` → `state=awaiting_confirmation`, `payload={kind:"tool_confirmation", tool, args, description}` → próximo turno usuário responde sim/não → orquestrador re-invoca com `confirm=True` ou cancela. Disjunção com fluxos de ingestão (feature 25) via `payload.kind` vs `payload.flow`.
  - **Disambiguação handler text vs feature 25**: `state.payload.kind == "tool_confirmation"` → orchestrator; `state.payload.flow in {"delta_ambiguous", ...}` → feature 25 callback. Estados `awaiting_file_classification` ficam com feature 25.
  - **Cache hit pula Turno 1** — economia de ~200 tokens por follow-up. Cache TTL = 30min (`STATE_TTL`).
  - **Locale via `LocaleConfigService.current_static()`** (feature 42) injetado no system prompt como `"respond in {locale}"`.
  - **Recent exchanges (feature 40)** injetadas no system prompt; até 10 pares; TTL 2h aplicado pelo `find_active_recent_exchanges`.
  - **Budget exceeded vira mensagem amigável**, não exception — UX consistente. PRD §7.5.9.
