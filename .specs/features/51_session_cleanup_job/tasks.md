# Tasks — Feature 51: session_cleanup_job

## Antes de Começar

Ler antes de escrever qualquer código:

- `CLAUDE.md` — convenções gerais. Especificamente:
  - Camadas: `scheduler/jobs/` é controller; `domain/services/` é onde mora regra cross-entidade pura.
  - "Imports lazy entre slices" — `bot/sender.py` consumido pelo cleanup via lazy import.
- `.specs/features/51_session_cleanup_job/spec.md` — contrato.
- `.specs/prd.md` §5.4.1 (336–351) — cleanup a cada 5min, notificação antes de resetar.
- `.specs/prd.md` §5.6.5 (514–578) — TTLs, mensagem típica, "estado expirando → notifica?" tabela.
- `.specs/schema.md` — `conversation_session`, `debate_session`.
- `polaris/conversation/domain/conversation_session.py` — `STATE_TTL`, `RECENT_EXCHANGES_TTL`, `DEBATE_MAX_DURATION`, métodos `is_state_expired`, `is_recent_exchanges_expired`, `transition_to`.
- `polaris/conversation/service.py::ConversationSessionService.reset_to_idle`.
- `polaris/conversation/repository.py` — `ConversationSessionRepository.find_by_user`. Pode faltar um método `list_expired_states(now, ttl)` — adicionar.
- `polaris/db/models/debate_session.py` + `polaris/db/enums.py::DebateStatus` (running/paused_awaiting_user/completed/abandoned).
- Verificar se existe `polaris/debate/repository.py` ou similar com acesso a `DebateSessionModel`. Se **não existe** ainda (slice debate ainda não desenvolvida), criar `polaris/conversation/_debate_repository.py` privado nesta feature **com nota explícita** apontando que features 53+ vão promover para slice própria. Ou criar `polaris/debate/__init__.py` + `repository.py` mínimo. **Decisão recomendada:** criar `polaris/debate/repository.py` mínimo (só `list_expired_paused`, `list_expired_running`, `mark_abandoned`) — quando feature 62 (`debate_checkpointer`) chegar, ela vai estender essa slice; é mais limpo do que privar dentro de `conversation/`.
- `polaris/i18n/translator.py` — API de tradução (`translate(key, *, locale, **vars)` ou similar — confirmar antes).
- `polaris/scheduler/jobs/morning_alerts.py` (criado pela feature 49) — pattern de wrapper UoW + lazy import do bot.
- `tests/integration/scheduler/test_morning_evening_jobs.py` — pattern de mock de `Bot.send_message` async.
- `.specs/notes.md` — "Cache em memória + invalidação explícita" (`conversation_session` é hot path; cuidado pra não interferir).

---

## Plano de Execução

3 grupos. **TDD aplica.**

- **Grupo 1 (sequencial):** testes do service + do job. **Pausa para aprovação.**
- **Grupo 2 (paralelo, 2 sub-grupos):** (A) `SessionCleanupService` + repos + i18n; (B) wrapper `scheduler/jobs/session_cleanup.py`.
- **Grupo 3 (sequencial):** registro no `__init__.py` + lint.

---

### Grupo 1 — Testes (one agent)

**Tarefa:** Escrever testes antes da implementação.

1. Criar `tests/integration/conversation/test_session_cleanup_service.py`:
   - Fixtures: `integration_db_session`, helper `_make_conversation(user_id, state, age: timedelta)` que insere via `ConversationSessionRepository`. Helper similar para debates.
   - `test_finds_expired_awaiting_states`: 3 conversations (`awaiting_debate_answer` há 31min, `awaiting_confirmation` há 31min, `idle` 5min). Afirma `find_expired_states` retorna 2 primeiros.
   - `test_ignores_within_ttl`: 29min → não retorna.
   - `test_finds_abandoned_debates`: 2 debates `paused_awaiting_user` (25h e 1h). Afirma 1 retorna.
   - `test_finds_silent_running_debate`: `running` 25h → retorna com `notify=False`.
   - `test_reset_conversation_idempotent`: chama `reset_expired_states(states)` 2x; segunda execução é no-op (já está `idle`).
   - `test_abandon_debate_idempotent`: 2x → segunda no-op (status já `abandoned`).
2. Criar `tests/integration/scheduler/test_session_cleanup_job.py`:
   - `test_job_registered`: cron `*/5 * * * *` + id correto.
   - `test_run_resets_and_notifies` (pt-BR default): conversation `awaiting_confirmation` há 31min; mock `Bot.send_message = AsyncMock()`; chama `run_session_cleanup(now=...)`; afirma `send_message` chamado 1x com texto contendo "30 min" (pt-BR); afirma DB `state == idle`.
   - `test_run_abandon_paused_debate`: `paused_awaiting_user` há 25h; afirma `status == abandoned` + 1 notificação.
   - `test_run_silent_running_debate`: `running` 25h → `abandoned` SEM `send_message`.
   - `test_run_dedup_conversation_and_debate`: conv `awaiting_debate_answer` com `state_payload={"debate_id":"<id>"}` referenciando debate `paused_awaiting_user` ambos > TTL/24h. Afirma **1** chamada de `send_message`.
   - `test_run_continues_when_send_fails`: bot raises `telegram.error.TelegramError`; afirma reset acontece; afirma `WARNING` log "notify failed".
   - `test_run_idempotent`: 2x → 2ª chamada loga 0 ações ou nada.
   - `test_run_locale_en_us`: setar locale `en-US` no DB; afirma mensagem em inglês.
   - `test_run_callable_directly`: `run_session_cleanup(now=...)` direto funciona.
3. Rodar: vermelho.

**Convenções obrigatórias:**

- Telegram async mockado.
- LLM mockado strict (mesmo que esta feature não use).
- Pydantic v2 onde aplicável.

**Parar após criar os testes. Aguardar aprovação.**

---

### Grupo 2 — Implementação (2 subagents em paralelo)

#### Grupo 2A — Domain service + repos + i18n (subagente 1, model: sonnet)

**Tarefa:** Implementar `SessionCleanupService` + adições aos repos + i18n keys.

1. Criar `polaris/conversation/domain/services/__init__.py` (vazio se não existe).
2. Criar `polaris/conversation/domain/services/expired_state.py`:
   ```python
   from dataclasses import dataclass
   from typing import Any, Literal

   @dataclass(frozen=True)
   class ExpiredState:
       telegram_user_id: int
       state: str
       state_payload: dict[str, Any] | None
       ttl_kind: Literal["state","recent_exchanges"]

   @dataclass(frozen=True)
   class ExpiredDebate:
       debate_id: str
       telegram_user_id: int
       pending_question: dict[str, Any] | None
       notify: bool  # False quando 'running' silently abandoned
   ```
3. Criar `polaris/conversation/domain/services/cleanup.py`:
   ```python
   class SessionCleanupService:
       def __init__(self, session: Session) -> None:
           self._conv_repo = ConversationSessionRepository(session)
           self._debate_repo = DebateSessionRepository(session)
           self._conv_service = ConversationSessionService(session)

       def find_expired_states(self, now: datetime) -> list[ExpiredState]: ...
       def find_abandoned_debates(self, now: datetime) -> list[ExpiredDebate]: ...
       def reset_expired_states(self, states: list[ExpiredState], *, now: datetime) -> int: ...
       def abandon_debates(self, debates: list[ExpiredDebate], *, now: datetime) -> int: ...
   ```
   - `find_expired_states`: query `conversation_session WHERE state != 'idle' AND state_updated_at < now - STATE_TTL`. Retorna `ExpiredState` com `ttl_kind="state"`.
   - `find_abandoned_debates`: query `debate_session WHERE status IN ('paused_awaiting_user','running') AND updated_at < now - DEBATE_MAX_DURATION`. `notify = True` quando `paused_awaiting_user`; `False` quando `running`.
   - `reset_expired_states`: for each → `conv_service.reset_to_idle(uid, now=now)`. Idempotente porque `reset_to_idle` já lida com estado já-idle.
   - `abandon_debates`: for each → `debate_repo.mark_abandoned(debate_id, now=now)` (no-op se já `abandoned`).
4. Criar `polaris/debate/__init__.py` + `polaris/debate/repository.py` mínimos:
   ```python
   class DebateSessionRepository:
       def __init__(self, session: Session) -> None:
           self._session = session

       def list_expired_paused(self, *, max_age: timedelta, now: datetime) -> list[DebateRecord]: ...
       def list_expired_running(self, *, max_age: timedelta, now: datetime) -> list[DebateRecord]: ...
       def mark_abandoned(self, debate_id: str, *, now: datetime) -> None: ...
   ```
   `DebateRecord` é dataclass mínima (`id`, `telegram_user_id`, `pending_question`, `status`). Sem promover a aggregate completo nesta feature — feature 62/63 vai expandir.
5. Adicionar i18n keys em `polaris/i18n/locales/pt-BR.json`:
   - `session_cleanup.awaiting_debate_answer`: `"Faz 30 min que aguardo sua resposta sobre o debate. Vou encerrar essa pendência — quando quiser retomar, é só pedir."`
   - `session_cleanup.awaiting_confirmation`: `"Faz 30 min que aguardo sua confirmação. Vou encerrar essa pendência — quando quiser retomar, é só pedir."`
   - `session_cleanup.awaiting_file_classification`: `"Faz 30 min que aguardo sua escolha sobre o arquivo. Vou encerrar essa pendência — quando quiser retomar, é só reenviar."`
   - `session_cleanup.debate_abandoned`: `"O debate ficou aberto há mais de 24h sem resposta. Marquei como encerrado — refaça a pergunta quando quiser."`
6. Adicionar mesmas keys em `en-US.json` traduzidas.

**Convenções:** mesmas do CLAUDE.md (inglês, loguru, sem docstrings triviais, Pydantic v2 onde aplicável).

#### Grupo 2B — Wrapper de scheduler + integração (subagente 2, model: sonnet)

**Tarefa:** Criar o wrapper de cron + lógica de envio.

1. Criar `polaris/scheduler/jobs/session_cleanup.py`:
   ```python
   from __future__ import annotations

   import asyncio
   from datetime import UTC, datetime

   from loguru import logger
   from telegram.error import TelegramError

   from polaris.conversation.domain.services.cleanup import SessionCleanupService
   from polaris.db import engine as _engine_module
   from polaris.i18n.translator import translate
   from polaris.scheduler import scheduled


   @scheduled(cron="*/5 * * * *")
   def run_session_cleanup(now: datetime | None = None) -> None:
       effective_now = now or datetime.now(UTC)
       with _engine_module.get_session() as session:
           try:
               service = SessionCleanupService(session)
               states = service.find_expired_states(effective_now)
               debates = service.find_abandoned_debates(effective_now)

               # Dedup: conversation states referencing an expired debate
               # are notified via the conversation message; the matching
               # debate is abandoned silently to avoid double-pinging.
               state_debate_ids = {
                   s.state_payload.get("debate_id")
                   for s in states
                   if s.state == "awaiting_debate_answer" and s.state_payload
               }
               debates_to_notify = [d for d in debates if d.debate_id not in state_debate_ids]
               debates_silent = [d for d in debates if d.debate_id in state_debate_ids]

               sent = 0
               for s in states:
                   if _notify_state(s):
                       sent += 1
               for d in debates_to_notify:
                   if d.notify and _notify_debate(d):
                       sent += 1

               service.reset_expired_states(states, now=effective_now)
               service.abandon_debates(debates + debates_silent, now=effective_now)
               session.commit()

               if states or debates:
                   logger.info(
                       "session_cleanup fired conversations_reset={} debates_abandoned={}",
                       len(states), len(debates),
                   )
               else:
                   logger.debug("session_cleanup: nothing to do")
           except Exception:
               session.rollback()
               logger.exception("session_cleanup failed")
               raise
   ```
2. Helpers `_notify_state(state) -> bool` e `_notify_debate(debate) -> bool`:
   - Resolvem locale ativo via `LocaleService.get_active().code`.
   - Resolvem texto via `translate(f"session_cleanup.{state.state}", locale=locale)` (ou `session_cleanup.debate_abandoned`).
   - Resolvem `chat_id == telegram_user_id` (single-user, conversa privada).
   - `bot = _get_bot_lazy()` (reusar helper criado pela feature 49 em `polaris.alerts.domain.services.dispatcher`; **se for usado fora do alert dispatcher, mover para `polaris/bot/__init__.py` como `get_bot_singleton()`** e deixar nota nas notes pos-build).
   - `try: asyncio.run(bot.send_message(chat_id=cid, text=msg)); return True except TelegramError: logger.warning("session_cleanup: notify failed user={} state={}", uid, state); return False`.
3. **Atenção ao deadlock asyncio dentro de `run_session_cleanup`**: APScheduler `BackgroundScheduler` roda em thread, sem loop ativo, então `asyncio.run` é seguro. Se feature 49 já estabeleceu helper sync `_send_message_sync`, reusar.

**Convenções:** mesmas + lazy imports onde fizer sentido pra preservar `polaris --version`.

---

### Grupo 3 — Wire-up e lint (one agent, model: haiku)

**Tarefa:** Registrar no scheduler + lint.

1. Modificar `polaris/scheduler/jobs/__init__.py`:
   ```python
   from polaris.scheduler.jobs import (
       evening_alerts as _evening,
       invoice_closing as _invoice_closing,
       monthly_materialization as _monthly,
       morning_alerts as _morning,
       session_cleanup as _session_cleanup,
   )
   ```
2. Re-exportar `SessionCleanupService` em `polaris/conversation/__init__.py` se a slice já exporta seus services (conferir).
3. Rodar `.venv/bin/pytest tests/integration/conversation/test_session_cleanup_service.py tests/integration/scheduler/test_session_cleanup_job.py -v` — verde.
4. Rodar `.venv/bin/pytest -q` — sem regressão.
5. `ruff format . && ruff check --fix --unsafe-fixes --select F401,I .`
6. `ruff check polaris/conversation polaris/debate polaris/scheduler polaris/i18n tests/integration/conversation tests/integration/scheduler` — zero erros.

---

## Condição de Conclusão

- Critérios em `spec.md` satisfeitos.
- `pytest tests/integration/conversation/test_session_cleanup_service.py tests/integration/scheduler/test_session_cleanup_job.py -v` verde.
- `pytest -q` sem regressão.
- `ruff check` zero erros.
- Atualizar `.specs/state.md`: feature 51 status `concluida`.
