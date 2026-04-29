# Tasks — Feature 41: tool_group_cache

## Antes de Começar

Leia antes de escrever qualquer linha:

- `.specs/features/41_tool_group_cache/spec.md`
- `CLAUDE.md`:
  - "Convenções de código — code em inglês"; "Sem print, só loguru"; "Sem comentários explicando o óbvio"
- `.specs/prd.md` [§5.6.1 Linguagem natural + function calling](../../prd.md#561-linguagem-natural--function-calling) — regra de cache do grupo no `state_payload`
- `.specs/tools.md` [§2.4 Cache de classificação](../../tools.md#cache-de-classificação) e [§3 Grupos](../../tools.md#3-grupos) — 6 nomes válidos
- `.specs/features/40_conversation_session_state/spec.md` — `ConversationSessionService` API e invariantes
- `polaris/conversation/service.py` — service da feature 40
- `polaris/conversation/__init__.py` — re-exports atuais
- `polaris/db/enums.py` — `ConversationState`

Não ler:

- Specs de feature 33 (consumidora)
- Specs das tools (features 34-39)

---

## Plano de Execução

TDD aplica — lógica de validação, merge dict, expiração via TTL herdado.

- **Grupo 1 — testes** (sequencial, **pausa para aprovação**): unit + integration.
- **Grupo 2 — implementação** (após aprovação): `tool_group_cache.py` + re-exports.

Não há paralelismo significativo aqui — feature pequena, 1 arquivo de produção + testes.

---

### Grupo 1 — Testes (um agente)

**Tarefa:** escrever testes — sem implementar.

1. Estrutura:
   - `tests/unit/conversation/test_tool_group_cache.py` — unit (mockando service)
   - `tests/integration/conversation/test_tool_group_cache.py` — integration

2. Cobertura conforme spec.md "Tests (unit)" e "Tests (integration)". Pontos específicos:
   - **Unit:** usar `unittest.mock.MagicMock` ou `pytest-mock` para `ConversationSessionService`; validar que `set_cached_group` chama `service.set_state` com payload merged
   - **Integration:** usar fixture `integration_db_session`; criar `ConversationSessionService(session)`; popular sessões com `set_state` para diferentes cenários (idle + payload null, idle + payload com `flow`, awaiting_confirmation, expired)
   - **TTL:** popular `state_updated_at = now - 31min`; passar `now` explícito ao `get_cached_group`; assert `None`
   - **`reset_to_idle` limpa cache:** chamar `set_cached_group` → `service.reset_to_idle` → `get_cached_group` retorna `None`
   - **Merge com `flow`:** popular sessão `state=awaiting_confirmation`, `payload={"flow": "delta_ambiguous", "data": {"id": 42}}` (precisa setar via `set_state` com state não-idle); chamar `set_cached_group(uid, "expenses")` — assert que `state_payload` tem **as 3 chaves** (`flow`, `data`, `tool_group`, `classified_at`). Edge raro mas exercitar
   - **Set state replace cache:** chamar `set_cached_group("expenses")` → `service.set_state(awaiting_confirmation, payload={"flow": "x"})` → `get_cached_group` retorna `None` (porque `set_state` substitui o payload todo)

3. **Parar após criar testes.** Aguardar aprovação.

---

### Grupo 2 — Implementação (um agente, sequencial após aprovação)

**Tarefa:** entregar `tool_group_cache.py` + re-exports.

1. Criar `polaris/conversation/tool_group_cache.py`:
   ```python
   from datetime import datetime, timedelta
   from typing import Any

   from loguru import logger

   from polaris.conversation.domain.conversation_session import STATE_TTL
   from polaris.conversation.service import ConversationSessionService
   from polaris.db.enums import ConversationState


   VALID_TOOL_GROUPS: frozenset[str] = frozenset(
       {"expenses", "cards", "forecasts", "alerts", "analysis", "system"}
   )
   TOOL_GROUP_CACHE_TTL: timedelta = STATE_TTL


   def set_cached_group(
       service: ConversationSessionService,
       telegram_user_id: int,
       group: str,
       *,
       now: datetime,
   ) -> None:
       if group not in VALID_TOOL_GROUPS:
           raise ValueError(
               f"unknown tool group: {group!r} (valid: {sorted(VALID_TOOL_GROUPS)})"
           )
       entity = service.get_or_create(telegram_user_id, now=now)
       existing_payload: dict[str, Any] = entity.state_payload or {}
       new_payload = {
           **existing_payload,
           "tool_group": group,
           "classified_at": now.isoformat(),
       }
       # Skip the service.set_state path because it would also touch
       # state_updated_at; we mutate the entity in place via the repo.
       entity.state_payload = new_payload
       # Invariant: state != idle requires non-null payload — preserved
       # because new_payload is always non-null here.
       service._repo.save(entity)  # noqa: SLF001 — friend access by design


   def get_cached_group(
       service: ConversationSessionService,
       telegram_user_id: int,
       *,
       now: datetime,
   ) -> str | None:
       entity = service._repo.find_by_user(telegram_user_id)  # noqa: SLF001
       if entity is None:
           return None
       payload = entity.state_payload
       if not payload:
           return None
       if entity.is_state_expired(now=now):
           return None
       value = payload.get("tool_group")
       if not isinstance(value, str):
           if value is not None:
               logger.warning(
                   "tool_group_cache: non-string tool_group for uid={} value={!r}",
                   telegram_user_id,
                   value,
               )
           return None
       if value not in VALID_TOOL_GROUPS:
           logger.warning(
               "tool_group_cache: invalid tool_group cached uid={} value={!r}",
               telegram_user_id,
               value,
           )
           return None
       return value


   def clear_cached_group(
       service: ConversationSessionService,
       telegram_user_id: int,
       *,
       now: datetime,
   ) -> None:
       entity = service._repo.find_by_user(telegram_user_id)  # noqa: SLF001
       if entity is None:
           return
       payload = entity.state_payload
       if not payload:
           return
       payload.pop("tool_group", None)
       payload.pop("classified_at", None)
       entity.state_payload = payload if payload else None
       # If the payload became None and state != idle, the invariant
       # would fire — but clearing cache should only happen in idle/cache
       # contexts. Caller responsibility: invariant violation here is a bug.
       if entity.state != ConversationState.idle and entity.state_payload is None:
           # Defensive: re-set to {} to avoid invariant break; log warning.
           logger.warning(
               "tool_group_cache: clear left empty payload while state={}; restoring {{}}",
               entity.state.value,
           )
           entity.state_payload = {}
       service._repo.save(entity)
   ```
   **Notas:**
   - Acesso a `service._repo` é deliberado — `tool_group_cache` é uma extensão da slice `conversation/`, não um caller externo. Alternativa: adicionar `service.update_state_payload(uid, payload, *, now)` ao service, mas isso polui a API com algo que só esta feature usa.
   - **Não** usar `service.set_state` porque `set_state` toca `state_updated_at` (refrescaria TTL) — não é o que queremos.
   - O cache é gravado quando o entity já existe (via `get_or_create` antes); `_repo.save` faz upsert.

2. Modificar `polaris/conversation/__init__.py`:
   - Adicionar imports e re-exports:
     ```python
     from polaris.conversation.tool_group_cache import (
         TOOL_GROUP_CACHE_TTL,
         VALID_TOOL_GROUPS,
         clear_cached_group,
         get_cached_group,
         set_cached_group,
     )
     ```
   - Adicionar nos `__all__`

3. Validar:
   - `pytest tests/unit/conversation/test_tool_group_cache.py tests/integration/conversation/test_tool_group_cache.py -v` passa
   - `pytest` (suíte completa) passa
   - `ruff check polaris tests` passa

**Convenções obrigatórias:**

- Code em inglês
- `loguru` em warnings (defensive); sem `print`
- Sem migration de schema
- Sem `pydantic.BaseModel` — cache é dict opaco

---

## Condição de Conclusão

- Todos os critérios de aceitação do `spec.md` satisfeitos
- `pytest tests/unit/conversation tests/integration/conversation` passa
- `pytest` (suíte completa) passa
- `ruff check polaris tests` passa
- Atualizar `.specs/state.md`: `41_tool_group_cache` → `concluida`
- Registrar em `.specs/notes.md`:
  - **Feature 41 — cache do grupo de tools mora em `state_payload`** com chaves `tool_group` (string) e `classified_at` (ISO8601). Convenção dos 6 grupos vem de tools.md §3. Set/get/clear ficam em `polaris/conversation/tool_group_cache.py`. **Onde aplicar:** feature 33 chama `get_cached_group` antes do Turno 1 e `set_cached_group` após classificar; clear é chamado quando o orquestrador detecta reset semântico.
  - **`set_cached_group` não toca `state_updated_at`** — TTL não é refrescado por cache hit. Razão: cache é metadata ortogonal à atividade; o que conta como "atividade" é resposta do usuário (`append_exchange`/`set_state`).
  - **Cache herda TTL do estado** (30min, alinhado com PRD §5.6.1). `is_state_expired` da entidade do feature 40 governa.
  - **Acesso a `service._repo` é justificado** — `tool_group_cache` é parte da slice, não caller externo. Alternativa rejeitada: adicionar método `update_state_payload` ao service polui a API.
  - **Merge dict, não replace** — `set_cached_group` preserva chaves existentes (`flow` da feature 25 coexiste com `tool_group`). Reset semântico via `service.set_state(idle, payload=None)` ou `reset_to_idle` apaga tudo de uma vez.
