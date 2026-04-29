# Tasks — Feature 40: conversation_session_state

## Antes de Começar

Leia antes de escrever qualquer linha:

- `.specs/features/40_conversation_session_state/spec.md`
- `CLAUDE.md`:
  - "DDD incremental — slice CRUD simples → `domain/<entity>.py` + `repository.py` + `mapper.py` + `service.py`"
  - "Convenções de nomenclatura — sufixos Service/Repository/Mapper; entidade sem sufixo"
  - "Service não comita; entrypoint owns UoW"
  - "Pydantic não é domínio — entidade é dataclass pura"
- `.specs/prd.md` [§5.6.5 Estado da conversa e continuidade](../../prd.md#565-estado-da-conversa-e-continuidade) — TTL multi-tipo, sliding window, máquina de estado
- `.specs/schema.md` [`conversation_session`](../../schema.md#conversation_session) — colunas já existentes
- `.specs/notes.md` — feature 25 (placeholder atual de `polaris/conversation/`), feature 22/23 (slices DDD exemplares: `expenses/`, `cards/`)
- `polaris/conversation/__init__.py` — placeholder atual (alvo do refactor)
- `polaris/db/models/conversation_session.py` — model existente
- `polaris/expenses/` e `polaris/cards/` — slices DDD de referência (layout, mapper, repository, service)
- `polaris/db/mapper.py` — `Mapper[ModelType, EntityType]` genérico
- `polaris/db/upsert.py` — helper `upsert` (feature 04)
- `polaris/bot/handlers/file_handler.py`, `polaris/bot/handlers/callback_handler.py` — call sites legacy a preservar

Não ler:

- Specs de features 33, 41, 51 (consumidoras desta feature)
- Specs de outras slices DDD da fase 1.4

---

## Plano de Execução

TDD aplica — domínio rico (transições, invariantes, FIFO), TTLs multi-tipo, mapper com serialização de exchanges, compat com feature 25.

- **Grupo 1 — testes** (sequencial, **pausa para aprovação**): unit + integration + compat tests para feature 25.
- **Grupo 2 — domain + exceptions** (paralelo com 3): entidade + value object + exceções. Sem dep em DB, ORM ou service.
- **Grupo 3 — mapper + repository + service** (paralelo com 2 mas mergea depois — service importa domain): persistência. Pode começar em paralelo escrevendo o esqueleto, mas integração final aguarda grupo 2.
- **Grupo 4 — refactor `polaris/conversation/__init__.py`** (sequencial após 2+3): swap-out interno mantendo API legacy.

---

### Grupo 1 — Testes (um agente)

**Tarefa:** escrever testes — sem implementar.

1. Estrutura:
   - `tests/unit/conversation/__init__.py` (vazio)
   - `tests/unit/conversation/test_domain.py` — Exchange + ConversationSession + transições + invariantes + TTL helpers
   - `tests/unit/conversation/test_service_logic.py` — service com repo mockado (find_active_state filtra idle/expirado, find_active_recent_exchanges filtra expirado)
   - `tests/integration/conversation/__init__.py` (vazio)
   - `tests/integration/conversation/test_repository.py` — find_by_user/save/delete/roundtrip
   - `tests/integration/conversation/test_service.py` — service end-to-end contra SQLite efêmero
   - `tests/integration/conversation/test_legacy_compat.py` — funções de módulo continuam funcionando idênticas

2. Cobertura conforme spec.md "Tests (unit)" e "Tests (integration)". Notas:
   - **Datetime nas asserts:** sempre passar `now=datetime(2026, 4, 29, 12, 0, tzinfo=UTC)` explícito; nunca `datetime.now()` (flaky)
   - **TTL boundary:** testar exatamente `ttl - 1s` (não expirou) e `ttl + 1s` (expirou)
   - **Trim FIFO:** popular 12 exchanges, asserir `len() == 10` e que os 2 mais antigos foram descartados
   - **Invariante state/payload:** `set_state(uid, state=awaiting_confirmation, payload=None, now=...)` levanta; `set_state(uid, state=idle, payload=None, now=...)` aceita; `set_state(uid, state=awaiting_confirmation, payload={"x":1}, now=...)` aceita
   - **Compat com feature 25:** chamadas legacy retornam o `ConversationSessionModel` (não a entidade) — preserve o tipo retornado para não quebrar `bot/handlers/`
   - **Recent exchanges JSON:** após save, ler raw JSON via `session.execute(text("SELECT recent_exchanges FROM conversation_session WHERE telegram_user_id=?"))` e asserir shape `[{"user","bot","ts"}]` com `ts` em ISO8601 com `+00:00` ou `Z`

3. **Parar após criar testes.** Aguardar aprovação.

---

### Grupo 2 — Domain (um agente, paralelo com 3, após aprovação)

**Tarefa:** entregar entidade pura + value object + exceções.

1. Criar `polaris/conversation/domain/__init__.py` (vazio).

2. Criar `polaris/conversation/domain/exceptions.py`:
   ```python
   class ConversationDomainError(Exception):
       """Base for conversation slice domain errors."""


   class InvalidConversationStateError(ConversationDomainError):
       """state != idle requires non-null state_payload."""
   ```

3. Criar `polaris/conversation/domain/conversation_session.py`:
   ```python
   from dataclasses import dataclass, field
   from datetime import UTC, datetime, timedelta
   from typing import Any

   from polaris.conversation.domain.exceptions import InvalidConversationStateError
   from polaris.db.enums import ConversationState


   STATE_TTL = timedelta(minutes=30)
   RECENT_EXCHANGES_TTL = timedelta(hours=2)
   DEBATE_MAX_DURATION = timedelta(hours=24)
   MAX_RECENT_EXCHANGES = 10


   @dataclass(frozen=True)
   class Exchange:
       user: str
       bot: str
       ts: datetime


   @dataclass
   class ConversationSession:
       telegram_user_id: int
       state: ConversationState
       state_payload: dict[str, Any] | None
       recent_exchanges: list[Exchange] = field(default_factory=list)
       state_updated_at: datetime | None = None
       last_message_at: datetime | None = None

       def __post_init__(self) -> None:
           if self.state != ConversationState.idle and self.state_payload is None:
               raise InvalidConversationStateError(
                   f"state={self.state.value} requires non-null state_payload"
               )

       def transition_to(
           self,
           state: ConversationState,
           payload: dict[str, Any] | None,
           *,
           now: datetime,
       ) -> None:
           if state != ConversationState.idle and payload is None:
               raise InvalidConversationStateError(
                   f"state={state.value} requires non-null payload"
               )
           self.state = state
           self.state_payload = payload
           self.state_updated_at = now
           self.last_message_at = now

       def reset_to_idle(self, *, now: datetime) -> None:
           self.transition_to(ConversationState.idle, None, now=now)

       def append_exchange(self, user: str, bot: str, *, now: datetime) -> None:
           self.recent_exchanges.append(Exchange(user=user, bot=bot, ts=now))
           if len(self.recent_exchanges) > MAX_RECENT_EXCHANGES:
               # FIFO trim — drop oldest
               drop = len(self.recent_exchanges) - MAX_RECENT_EXCHANGES
               self.recent_exchanges = self.recent_exchanges[drop:]
           self.last_message_at = now

       def is_state_expired(self, *, now: datetime, ttl: timedelta = STATE_TTL) -> bool:
           if self.state == ConversationState.idle:
               return False
           if self.state_updated_at is None:
               return False
           updated = self.state_updated_at
           if updated.tzinfo is None:
               updated = updated.replace(tzinfo=UTC)
           return (now - updated) > ttl

       def is_recent_exchanges_expired(
           self, *, now: datetime, ttl: timedelta = RECENT_EXCHANGES_TTL
       ) -> bool:
           if self.last_message_at is None:
               return True
           last = self.last_message_at
           if last.tzinfo is None:
               last = last.replace(tzinfo=UTC)
           return (now - last) > ttl
   ```

4. Validar `pytest tests/unit/conversation/test_domain.py -v` passa.

---

### Grupo 3 — Mapper + Repository + Service (um agente, paralelo com 2, após aprovação)

**Tarefa:** entregar persistência + service completo.

1. Criar `polaris/conversation/mapper.py`:
   ```python
   from datetime import UTC, datetime

   from polaris.conversation.domain.conversation_session import ConversationSession, Exchange
   from polaris.db.mapper import Mapper
   from polaris.db.models.conversation_session import ConversationSessionModel


   class ConversationSessionMapper(
       Mapper[ConversationSessionModel, ConversationSession]
   ):
       _model_cls = ConversationSessionModel

       def to_entity(self, model: ConversationSessionModel) -> ConversationSession:
           exchanges_raw = model.recent_exchanges or []
           exchanges: list[Exchange] = []
           for item in exchanges_raw:
               ts_raw = item["ts"]
               ts = datetime.fromisoformat(ts_raw.replace("Z", "+00:00"))
               if ts.tzinfo is None:
                   ts = ts.replace(tzinfo=UTC)
               exchanges.append(Exchange(user=item["user"], bot=item["bot"], ts=ts))
           return ConversationSession(
               telegram_user_id=model.telegram_user_id,
               state=model.state,
               state_payload=model.state_payload,
               recent_exchanges=exchanges,
               state_updated_at=model.state_updated_at,
               last_message_at=model.last_message_at,
           )

       def to_model(
           self,
           entity: ConversationSession,
           *,
           row: ConversationSessionModel | None = None,
       ) -> ConversationSessionModel:
           target = row or ConversationSessionModel(
               telegram_user_id=entity.telegram_user_id,
               state=entity.state,
               state_payload=entity.state_payload,
           )
           target.state = entity.state
           target.state_payload = entity.state_payload
           target.recent_exchanges = [
               {"user": ex.user, "bot": ex.bot, "ts": ex.ts.isoformat()}
               for ex in entity.recent_exchanges
           ]
           if entity.state_updated_at is not None:
               target.state_updated_at = entity.state_updated_at
           if entity.last_message_at is not None:
               target.last_message_at = entity.last_message_at
           return target
   ```

2. Criar `polaris/conversation/repository.py`:
   ```python
   from sqlalchemy.orm import Session

   from polaris.conversation.domain.conversation_session import ConversationSession
   from polaris.conversation.mapper import ConversationSessionMapper
   from polaris.db.models.conversation_session import ConversationSessionModel


   class ConversationSessionRepository:
       def __init__(self, session: Session) -> None:
           self._session = session
           self._mapper = ConversationSessionMapper()

       def find_by_user(self, telegram_user_id: int) -> ConversationSession | None:
           row = self._session.get(ConversationSessionModel, telegram_user_id)
           return self._mapper.to_entity(row) if row is not None else None

       def save(self, entity: ConversationSession) -> ConversationSession:
           row = self._session.get(ConversationSessionModel, entity.telegram_user_id)
           if row is None:
               row = self._mapper.to_model(entity)
               self._session.add(row)
           else:
               self._mapper.to_model(entity, row=row)
           self._session.flush()
           return self._mapper.to_entity(row)

       def delete_by_user(self, telegram_user_id: int) -> None:
           row = self._session.get(ConversationSessionModel, telegram_user_id)
           if row is not None:
               self._session.delete(row)
               self._session.flush()
   ```
   Justificativa de não usar helper `upsert`: `conversation_session` tem PK simples (`telegram_user_id`) e raramente conflita; `session.get + save` é mais simples e idêntico ao padrão usado em outras slices CRUD-like. **Mas** se o caller chamar `save()` em pipeline com outro processo escrevendo (impossível em single-container), o upsert seria mais robusto. MVP fica com get+save.

3. Criar `polaris/conversation/service.py`:
   ```python
   from datetime import datetime
   from typing import Any

   from sqlalchemy.orm import Session

   from polaris.conversation.domain.conversation_session import (
       MAX_RECENT_EXCHANGES,
       RECENT_EXCHANGES_TTL,
       STATE_TTL,
       DEBATE_MAX_DURATION,
       ConversationSession,
       Exchange,
   )
   from polaris.conversation.repository import ConversationSessionRepository
   from polaris.db.enums import ConversationState


   class ConversationSessionService:
       def __init__(self, session: Session) -> None:
           self._repo = ConversationSessionRepository(session)

       def get_or_create(self, telegram_user_id: int, *, now: datetime) -> ConversationSession:
           existing = self._repo.find_by_user(telegram_user_id)
           if existing is not None:
               return existing
           created = ConversationSession(
               telegram_user_id=telegram_user_id,
               state=ConversationState.idle,
               state_payload=None,
               recent_exchanges=[],
               state_updated_at=now,
               last_message_at=now,
           )
           return self._repo.save(created)

       def set_state(
           self,
           telegram_user_id: int,
           *,
           state: ConversationState,
           payload: dict[str, Any] | None,
           now: datetime,
       ) -> ConversationSession:
           entity = self.get_or_create(telegram_user_id, now=now)
           entity.transition_to(state, payload, now=now)
           return self._repo.save(entity)

       def reset_to_idle(self, telegram_user_id: int, *, now: datetime) -> ConversationSession:
           return self.set_state(
               telegram_user_id, state=ConversationState.idle, payload=None, now=now
           )

       def append_exchange(
           self,
           telegram_user_id: int,
           *,
           user: str,
           bot: str,
           now: datetime,
       ) -> ConversationSession:
           entity = self.get_or_create(telegram_user_id, now=now)
           entity.append_exchange(user, bot, now=now)
           return self._repo.save(entity)

       def find_active_state(
           self, telegram_user_id: int, *, now: datetime
       ) -> ConversationSession | None:
           entity = self._repo.find_by_user(telegram_user_id)
           if entity is None or entity.state == ConversationState.idle:
               return None
           if entity.is_state_expired(now=now):
               return None
           return entity

       def find_active_recent_exchanges(
           self, telegram_user_id: int, *, now: datetime
       ) -> list[Exchange]:
           entity = self._repo.find_by_user(telegram_user_id)
           if entity is None:
               return []
           if entity.is_recent_exchanges_expired(now=now):
               return []
           return entity.recent_exchanges
   ```

4. Validar `pytest tests/integration/conversation -v` passa (depois que grupo 4 mexer no `__init__.py`, todos os tests precisam estar ok).

---

### Grupo 4 — Refactor `__init__.py` (compat) (um agente, sequencial após 2+3)

**Tarefa:** swap-out das funções de módulo do placeholder por wrappers finos sobre `ConversationSessionService` mantendo assinatura idêntica.

1. Modificar `polaris/conversation/__init__.py`:
   ```python
   """Conversation slice — state machine + sliding window.

   Wraps ConversationSessionService for legacy call sites of feature 25
   (polaris.bot.handlers.{file_handler,callback_handler}). New code should
   use ConversationSessionService directly.
   """

   from datetime import UTC, datetime, timedelta
   from typing import Any

   from sqlalchemy.orm import Session

   from polaris.conversation.domain.conversation_session import (
       DEBATE_MAX_DURATION,
       MAX_RECENT_EXCHANGES,
       RECENT_EXCHANGES_TTL,
       STATE_TTL,
       ConversationSession,
       Exchange,
   )
   from polaris.conversation.domain.exceptions import (
       ConversationDomainError,
       InvalidConversationStateError,
   )
   from polaris.conversation.repository import ConversationSessionRepository
   from polaris.conversation.service import ConversationSessionService
   from polaris.db.enums import ConversationState
   from polaris.db.models.conversation_session import ConversationSessionModel


   DEFAULT_TTL = STATE_TTL  # alias preserved for feature 25 callers


   def get_or_create_session(
       session: Session, telegram_user_id: int
   ) -> ConversationSessionModel:
       """Legacy compat — returns the ORM Model directly. New code should call
       ConversationSessionService.get_or_create() and consume the entity."""
       now = datetime.now(UTC)
       ConversationSessionService(session).get_or_create(telegram_user_id, now=now)
       row = session.get(ConversationSessionModel, telegram_user_id)
       assert row is not None
       return row


   def set_state(
       session: Session,
       telegram_user_id: int,
       *,
       state: ConversationState,
       payload: dict[str, Any] | None,
       now: datetime | None = None,
   ) -> None:
       effective_now = now or datetime.now(UTC)
       ConversationSessionService(session).set_state(
           telegram_user_id, state=state, payload=payload, now=effective_now
       )


   def reset_to_idle(
       session: Session, telegram_user_id: int, *, now: datetime | None = None
   ) -> None:
       effective_now = now or datetime.now(UTC)
       ConversationSessionService(session).reset_to_idle(
           telegram_user_id, now=effective_now
       )


   def is_expired(
       row: ConversationSessionModel,
       *,
       now: datetime | None = None,
       ttl: timedelta = DEFAULT_TTL,
   ) -> bool:
       if row.state == ConversationState.idle:
           return False
       effective_now = now or datetime.now(UTC)
       updated = row.state_updated_at
       if updated.tzinfo is None:
           updated = updated.replace(tzinfo=UTC)
       return (effective_now - updated) > ttl


   __all__ = [
       "DEBATE_MAX_DURATION",
       "DEFAULT_TTL",
       "MAX_RECENT_EXCHANGES",
       "RECENT_EXCHANGES_TTL",
       "STATE_TTL",
       "ConversationDomainError",
       "ConversationSession",
       "ConversationSessionRepository",
       "ConversationSessionService",
       "Exchange",
       "InvalidConversationStateError",
       "get_or_create_session",
       "is_expired",
       "reset_to_idle",
       "set_state",
   ]
   ```
   - `set_state` legacy: chama service que toca tanto `state_updated_at` quanto `last_message_at` (via `transition_to`). Idêntico ao placeholder.
   - `is_expired` legacy: idêntico ao placeholder (não usa o service nem a entidade — opera no Model direto, mantendo regra "idle nunca expira"). Razão: feature 25 chama `is_expired(row=ConversationSessionModel)` direto; mantemos a função operando no Model pra não tocar o call site.

2. Validar:
   - `pytest tests/integration/conversation tests/integration/bot -v` passa
   - `pytest` (suíte completa) passa
   - `ruff check polaris tests` passa

**Convenções obrigatórias:**

- Code em inglês
- Domain não importa `polaris.db`, `sqlalchemy`, `pydantic`
- Repository sem `if/else` de regra; só converte ORM↔entidade
- Service não comita; entrypoint owns UoW
- `loguru` em logs (sem `print`); mensagens em inglês

---

## Condição de Conclusão

- Todos os critérios de aceitação do `spec.md` satisfeitos
- `pytest tests/unit/conversation tests/integration/conversation tests/integration/bot tests/integration/db` passa
- `pytest` (suíte completa) passa
- `ruff check polaris tests` passa
- Atualizar `.specs/state.md`: `40_conversation_session_state` → `concluida`
- Registrar em `.specs/notes.md`:
  - **Feature 40 — slice `polaris/conversation/` promovida a DDD completo (orchestration/adapter).** Layout: `domain/conversation_session.py` (entidade rica + value object `Exchange`), `domain/exceptions.py`, `mapper.py`, `repository.py`, `service.py`. **Onde aplicar:** features 33 (orquestrador), 41 (tool group cache), 51 (cleanup job) consomem `ConversationSessionService`; tests novos não devem mais chamar funções de módulo legacy.
  - **Funções `polaris.conversation.{get_or_create_session, set_state, reset_to_idle, is_expired}`** mantidas como wrappers finos para compat com feature 25; `is_expired` opera no Model (não convertido pra entidade) para não impactar `bot/handlers/`. Novas chamadas usam o service direto.
  - **TTL multi-tipo:** `STATE_TTL=30min`, `RECENT_EXCHANGES_TTL=2h`, `DEBATE_MAX_DURATION=24h`. PRD §5.6.5. Constantes vivem em `polaris.conversation.domain.conversation_session` e são re-exportadas. **`DEBATE_MAX_DURATION`** é consumido por feature 51 (cleanup do `debate_session.updated_at`).
  - **`append_exchange` toca apenas `last_message_at`**, não `state_updated_at`. Razão: histórico passivo não deve resetar TTL de pendência. **`set_state` toca ambos** — atividade explícita do usuário.
  - **`MAX_RECENT_EXCHANGES = 10`** com FIFO trim no append. PRD §5.6.5 default.
  - **Invariante `state ≠ idle ⇒ state_payload != None`** validada no `__post_init__` da entidade e em `transition_to`/`set_state`. Levanta `InvalidConversationStateError`. Caller pode passar `payload=None` apenas quando `state=idle`.
