# Feature 51 — session_cleanup_job

## Objetivo

Job cron que roda **a cada 5 minutos** varrendo `conversation_session` e `debate_session` em busca de estados com **ação pendente** que excederam o TTL configurado ([PRD §5.4.1](../../prd.md#541-arquitetura-baseada-em-jobs-agendados), [§5.6.5](../../prd.md#565-estado-da-conversa-e-continuidade)). Para cada um:

1. **Notifica o usuário no Telegram** ("Faz 30 min que aguardo sua resposta sobre [contexto]. Vou encerrar essa pendência — quando quiser retomar, é só pedir.").
2. Reseta `conversation_session.state` → `idle` (e zera `state_payload`).
3. Para `debate_session`: marca `status` → `abandoned`.

Estados sem ação pendente (memória passiva — `recent_exchanges` expirando) **não** geram notificação; só reset silencioso. Estados que continuam dentro do TTL são ignorados (return early). É uma feature pequena mas crítica: sem ela, o usuário fica perdido sobre o que o bot ainda está esperando, e debates pausados acumulam sem fechar.

Destrava: notificação de expiração nos fluxos `awaiting_*` e `paused_awaiting_user` ([use_cases.md §7](../../use_cases.md): "Job de cleanup das sessões expiradas (a cada 5min)").

---

## Referência nos Specs

- prd.md: §5.4.1 (`A cada 5 minutos (cleanup)` — cleanup job; notifica antes de resetar)
- prd.md: §5.6.5 (linhas 514–578) — TTLs (state 30min, recent_exchanges 2h, debate 24h); tabela "estado expirando → notifica?"; mensagem típica
- schema.md: `conversation_session` (state, state_payload, state_updated_at, last_message_at), `debate_session` (status enum: `running|paused_awaiting_user|completed|abandoned`, `created_at`/`updated_at`)
- tools.md: nenhuma tool implementada
- use_cases.md: §7 (Job de cleanup das sessões expiradas a cada 5min)

---

## Arquivos Envolvidos

**Criar:**

- `polaris/scheduler/jobs/session_cleanup.py` — `@scheduled(cron="*/5 * * * *") def run_session_cleanup(now: datetime | None = None) -> None`. UoW por execução: 1 sessão DB, processa todas as expirações, commita.
- `polaris/conversation/domain/services/cleanup.py` — `SessionCleanupService` com `find_expired_states(now) -> list[ExpiredState]` e `find_abandoned_debates(now) -> list[ExpiredDebate]`. Pure domain logic — recebe `Session`, retorna value objects. Não envia mensagens.
- `polaris/conversation/domain/services/expired_state.py` — `@dataclass(frozen=True) class ExpiredState(telegram_user_id, state, state_payload, ttl_kind: Literal["state","recent_exchanges"])` e `@dataclass(frozen=True) class ExpiredDebate(debate_id, telegram_user_id, pending_question)`.
- `polaris/i18n/locales/pt-BR.json` (modificar) — chaves novas:
  - `session_cleanup.awaiting_debate_answer`: `"Faz 30 min que aguardo sua resposta sobre o debate. Vou encerrar essa pendência — quando quiser retomar, é só pedir."`
  - `session_cleanup.awaiting_confirmation`: `"Faz 30 min que aguardo sua confirmação. Vou encerrar essa pendência — quando quiser retomar, é só pedir."`
  - `session_cleanup.awaiting_file_classification`: `"Faz 30 min que aguardo sua escolha sobre o arquivo. Vou encerrar essa pendência — quando quiser retomar, é só reenviar."`
  - `session_cleanup.debate_abandoned`: `"O debate sobre {topic} ficou aberto há mais de 24h sem resposta. Marquei como encerrado — refaça a pergunta quando quiser."`
- `polaris/i18n/locales/en-US.json` (modificar) — mesmas chaves traduzidas.
- `tests/integration/scheduler/test_session_cleanup_job.py` — registro + smoke E2E com scheduler real.
- `tests/integration/conversation/test_session_cleanup_service.py` — domain service: identifica expirados corretamente; reset/abandon idempotente.

**Modificar:**

- `polaris/scheduler/jobs/__init__.py` — importar o novo módulo.
- `polaris/conversation/__init__.py` — re-exportar `SessionCleanupService` (opcional, conforme padrão da slice).

---

## Critérios de Aceitação

**Registro do job:**

- [ ] Importar `polaris.scheduler.jobs` (ou `.session_cleanup`) adiciona `("*/5 * * * *", run_session_cleanup)` em `_REGISTERED_JOBS`.
- [ ] Cron `"*/5 * * * *"` — a cada 5 minutos, no `Settings.timezone`.
- [ ] `run_session_cleanup(now=datetime(...))` chamado direto continua funcionando (decorator preserva signature).

**Identificação de expiração — `conversation_session`:**

- [ ] `state == awaiting_debate_answer` com `now - state_updated_at > STATE_TTL` (30min): **notifica** + reset.
- [ ] `state == awaiting_confirmation` com `now - state_updated_at > STATE_TTL`: **notifica** + reset.
- [ ] `state == awaiting_file_classification` com `now - state_updated_at > STATE_TTL`: **notifica** + reset.
- [ ] `state == idle` com `recent_exchanges_expired (2h)`: **silencioso** (sem notificação) + zerar `recent_exchanges` (já feito no service, mas o cleanup força a passagem). Nota: implementação **pode** simplesmente ignorar este caso porque `find_active_recent_exchanges` já trata a expiração lazy — decisão: cleanup só foca em estados com ação pendente. Recent_exchanges decai naturalmente; sem ação aqui.
- [ ] `state == idle` em geral: ignorado.
- [ ] Reset usa `ConversationSessionService.reset_to_idle(telegram_user_id, now=now)` — service existente.

**Identificação de expiração — `debate_session`:**

- [ ] `status == 'paused_awaiting_user'` com `now - updated_at > DEBATE_MAX_DURATION` (24h): **notifica** + `status = abandoned`.
- [ ] `status == 'running'` com `now - updated_at > DEBATE_MAX_DURATION`: marca `abandoned` (sem notificação — running sem updates por 24h é situação degradada; notes.md prevê).
  - Decisão de implementação: notificar **só** no caso `paused_awaiting_user` (tem `pending_question` no payload, faz sentido lembrar usuário). `running` parado é abandono silencioso.
- [ ] Reset preserva `id`, `snapshot_data`, `r1_messages`, `r2_messages` (auditoria); só muda `status` + `updated_at`.

**Notificação:**

- [ ] Mensagem em pt-BR/en-US via i18n (`session_cleanup.<state>` ou `session_cleanup.debate_abandoned`).
- [ ] Para `awaiting_debate_answer` com `state_payload` contendo `debate_id` referenciando um debate ainda `paused_awaiting_user`: notifica **uma vez só** — o cleanup do `conversation_session` e o cleanup do `debate_session` correspondem ao mesmo evento; evitar duplicar mensagem. Implementação: ao processar `conversation_session` em `awaiting_debate_answer`, se o debate referenciado **já passou de 24h**, notifica via `session_cleanup.debate_abandoned`; senão usa `session_cleanup.awaiting_debate_answer`. O passo seguinte (cleanup do debate) **não** re-notifica se o conversation_session associado já tratou.
- [ ] `chat_id` resolvido como `telegram_user_id` da própria sessão (single-user: cada `conversation_session` é por usuário; o chat com o bot tem `chat_id == telegram_user_id` em conversas privadas — pattern já em `polaris/bot/sender.py`).
- [ ] `bot.send_message` é `AsyncMock` em testes; em produção usa o `Bot` cacheado pelo dispatcher (feature 49 já cria o helper `_get_bot_lazy`). **Reusa esse helper** — não duplica.
- [ ] Falha do `send_message` é logada (`ERROR`) mas **não** aborta o reset/abandon. Reset acontece mesmo se notificação falhar (estado fica consistente).

**UoW e idempotência:**

- [ ] Job abre 1 sessão DB; processa todos os expirados; commita 1 vez no fim. Falha → rollback total.
- [ ] Re-execução imediata após sucesso encontra 0 expirados (todos foram resetados/abandonados).
- [ ] Sem expirados → log `DEBUG "session_cleanup: nothing to do"` e retorna; não loga `INFO` para evitar ruído (cron roda 288 vezes/dia).

**Observabilidade:**

- [ ] `INFO "session_cleanup fired conversations_reset={N} debates_abandoned={M}"` quando há ação. Sem `INFO` quando 0/0 (vide acima).
- [ ] `WARNING` se notificação falhar: `"session_cleanup: notify failed user={uid} state={state}"` (sem PII do payload).

**Testes:**

- [ ] `test_session_cleanup_service.py`:
  - `test_finds_expired_awaiting_states`: cria 3 conversations — `awaiting_debate_answer` há 31min, `awaiting_confirmation` há 31min, `idle` há 5min. Afirma `find_expired_states` retorna os 2 primeiros, ordenados por `state_updated_at` ASC.
  - `test_ignores_within_ttl`: conversation `awaiting_*` há 29min — não é expirada.
  - `test_finds_abandoned_debates`: cria 2 debates `paused_awaiting_user` — um há 25h (expirado), outro há 1h (não). Afirma só o primeiro retorna.
  - `test_running_debate_over_24h_abandoned_silently`: status `running` com `updated_at` 25h atrás → retorna em `find_abandoned_debates` mas com flag `silent=True` (decisão de schema da `ExpiredDebate` — incluir `notify: bool` como campo).
- [ ] `test_session_cleanup_job.py`:
  - `test_job_registered`: cron e id corretos.
  - `test_run_resets_and_notifies`: setup com 1 conversation `awaiting_confirmation` há 31min; mock bot async; chama `run_session_cleanup(now=...)`; afirma `bot.send_message` chamado 1x com chat_id correto e texto contendo "30 min" (pt-BR default); afirma DB tem `state == idle`.
  - `test_run_abandon_paused_debate`: setup `paused_awaiting_user` há 25h; afirma debate vira `abandoned` + 1 notificação.
  - `test_run_silent_running_debate`: `running` há 25h; afirma `abandoned` mas `send_message` NÃO chamado.
  - `test_run_dedup_conversation_and_debate`: conversation `awaiting_debate_answer` referenciando debate `paused_awaiting_user` ambos > 24h. Afirma **1** notificação total (não 2).
  - `test_run_continues_when_send_fails`: bot raises `TelegramError`; assert reset/abandon ainda aconteceram; assert WARNING log.
  - `test_run_idempotent`: chama 2x; assert `INFO` log com 0 ações na 2ª.
  - `test_run_locale_switch`: locale `en-US` → mensagem em inglês.
- [ ] LLM nunca chamado (esta feature não usa LLM); `respx` strict.

---

## Fora do Escopo

- **Notificação de `recent_exchanges` expirando**: silencioso por design (PRD §5.6.5 tabela).
- **Notificação de TTL configurável pelo usuário**: TTLs são constantes em `polaris/conversation/domain/conversation_session.py` (`STATE_TTL`, `DEBATE_MAX_DURATION`). Mudar exige edit de código + restart.
- **Cleanup de outras tabelas** (`llm_usage` antigos, `alert_history` antigos): pós-MVP (feature de retenção dedicada).
- **Backoff em send_message** falho: próxima execução do cron tenta? **Não** — esta feature reseta o estado mesmo se a notificação falhar; o usuário só não recebe o aviso, mas o estado fica consistente. Sem retry interno.
- **Reativação de debate `abandoned`** quando o usuário responde tardiamente: PRD §5.6.5 explicita que default é descartar; usuário precisa refazer a pergunta. Pós-MVP avaliar.
