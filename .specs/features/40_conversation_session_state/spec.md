# Feature 40 — conversation_session_state

## Objetivo

Entregar o **módulo conversacional completo** (PRD §5.6.5) — máquina de estado da `conversation_session` com **sliding window** de `recent_exchanges`, TTLs por tipo, e API de transição que vira o "system of record" do contexto de chat. A feature 25 (ingestion handlers) já entregou um placeholder mínimo (`get_or_create_session`/`set_state`/`reset_to_idle`/`is_expired` com TTL único de 30min) — esta feature substitui o placeholder pela implementação canônica do PRD §5.6.5.

A entrega cobre:

1. **Sliding window `recent_exchanges`.** Lista FIFO de pares `{user_message, bot_response, timestamp}` persistida em `conversation_session.recent_exchanges` (JSON column). Default **N=10** pares (PRD §5.6.5). API: `append_exchange(session, telegram_user_id, user_msg, bot_response)` — append + trim automático.
2. **TTLs multi-tipo.** Três TTLs distintos com semântica do PRD §5.6.5:
   - **`state` / `state_payload`** — 30 min (já existe na feature 25 como `DEFAULT_TTL`)
   - **`recent_exchanges`** — 2 horas (memória passiva)
   - **`debate_session` (max duration)** — 24 horas (consumido pelo cleanup job da feature 51, não desta)
   Helper `is_state_expired(row, *, now)` (rebaptizando `is_expired`) e `is_recent_exchanges_expired(row, *, now)` separados.
3. **Slice DDD `polaris/conversation/`** — promove a slice de placeholder a slice DDD completa (orchestration/adapter), seguindo o template de `expenses/`/`cards/`. Layout:
   - `domain/conversation_session.py` — dataclass entidade com métodos `transition_to`, `append_exchange`, `is_state_expired`, `is_recent_exchanges_expired` (regra rica: invariante "estado ≠ idle implica state_payload != None")
   - `mapper.py` — `ConversationSessionMapper(Mapper[ConversationSessionModel, ConversationSession])`
   - `repository.py` — `ConversationSessionRepository(session)` com `find_by_user`, `save`, `delete_by_user`
   - `service.py` — `ConversationSessionService(session)` com API hot-path (`get_or_create`, `set_state`, `reset_to_idle`, `append_exchange`, `find_active_state`, `find_active_recent_exchanges`)
4. **Compatibilidade reversa com feature 25.** Os call sites em `polaris/bot/handlers/{file_handler,callback_handler}.py` continuam usando as funções de módulo do `polaris/conversation/__init__.py`. As funções viram **wrappers finos** sobre o `ConversationSessionService` — assinaturas idênticas, comportamento idêntico (mesmo TTL de 30min na função `is_expired` legacy alias). Tests de feature 25 continuam passando.
5. **`recent_exchanges` é dict JSON-friendly, não objeto opaco.** Cada exchange é `{"user": str, "bot": str, "ts": iso8601_str}`; `append_exchange` aceita strings já formatadas ou cria via helper; clamp pra MAX_WINDOW_SIZE=10. Nada de Pydantic na coluna (JSON é só fronteira).
6. **Helpers de leitura para o orchestrator (feature 33).** `service.find_active_recent_exchanges(uid, *, now)` retorna `list[Exchange]` apenas se `last_message_at` está dentro do TTL de 2h; senão retorna `[]` + log debug. Orchestrator do feature 33 consome isso para popular o context window do LLM em chamadas de Turno 2.

Decisões deliberadas:

- **`debate_session` max-duration (24h) NÃO é desta feature.** A coluna não existe em `debate_session` ainda; a regra é aplicada pelo cleanup job (feature 51) que percorre `debate_session.updated_at`. Feature 40 entrega só os TTLs que residem em `conversation_session` (state + recent_exchanges).
- **Não notificar usuário em expiração** — a notificação na expiração de `state` (PRD §5.6.5 "Notificação na expiração") é responsabilidade do cleanup job (feature 51). Esta feature 40 expõe os helpers `is_state_expired` / `find_active_state`; o job consome.
- **`recent_exchanges` JSON column já existe** (schema.md `conversation_session.recent_exchanges JSON`). Não há migration de schema. Feature 40 é puramente código.
- **`MAX_RECENT_EXCHANGES = 10`** literal no `polaris/conversation/service.py` — exposto como constante. Trocar via configuração futura sai barato; MVP fixa.
- **TTLs como `timedelta` constantes module-level**: `STATE_TTL = timedelta(minutes=30)`, `RECENT_EXCHANGES_TTL = timedelta(hours=2)`, `DEBATE_MAX_DURATION = timedelta(hours=24)` (constante mas consumida por feature 51). Re-exportado de `polaris.conversation`.
- **`set_state` continua transparente.** Atualiza `state`, `state_payload`, `state_updated_at` E `last_message_at` ao mesmo tempo (placeholder atual já faz isso). Justificativa: cada `set_state` representa atividade do usuário — toca tanto o TTL de `state` quanto o de `recent_exchanges`.
- **`append_exchange` toca SÓ `last_message_at`**, não `state_updated_at`. Razão: histórico passivo não deve resetar TTL de pendência. Se o usuário responde uma pergunta de `awaiting_debate_answer`, a feature 33 chama `set_state(state=idle)` — explícito, não deriva.
- **Service não comita**, entrypoint owns UoW (CLAUDE.md). Bot handler abre `get_session()`, chama `ConversationSessionService(session).append_exchange(...)`, comita.
- **Entidade pura `ConversationSession`** — métodos `append_exchange(user, bot, *, now)` e `transition_to(state, payload, *, now)` mutam atributos da dataclass (não retornam novos objetos). Mapper sincroniza pra ORM.
- **Nada de `pydantic.BaseModel` no domain.** CLAUDE.md "Pydantic não é domínio" — usamos dataclass. Para `recent_exchanges` o tipo é `list[dict[str, Any]]` na fronteira; podemos wrapping num value object frozen `Exchange(user: str, bot: str, ts: datetime)` se ajudar testes, mas a serialização final é dict JSON-friendly.
- **Migração de feature 25.** O placeholder `polaris/conversation/__init__.py` (dump de funções de módulo) vira **API pública** que delega ao service. Funções `get_or_create_session(session, uid)` / `set_state(...)` / `reset_to_idle(...)` / `is_expired(row, *, now, ttl)` continuam exportadas com mesma assinatura — internamente instanciam o service. **`is_expired(row, ttl=DEFAULT_TTL)` mantém o default de 30min** (compat). Novas chamadas usam `ConversationSessionService` direto.
- **`DEFAULT_TTL` exportado continua** (compat com feature 25). Adicionalmente exporta `STATE_TTL`, `RECENT_EXCHANGES_TTL`, `MAX_RECENT_EXCHANGES`.
- **Sem dependência de feature 33 ou 41.** Feature 40 é dependência direta delas — não pode importar nem fazer assumption sobre `tool_group_cache`. O `state_payload` continua `dict[str, Any]` opaco aqui; a feature 41 usa essa mesma coluna pra cachear o tool group.
- **Sem migração de schema.** A tabela `conversation_session` (criada pela feature 03) já tem todas as colunas necessárias.

Esta feature **não** entrega: cleanup job (feature 51), notificação ao usuário em expiração (feature 51), tool group cache (feature 41), orchestrator do bot (feature 33), schemas Pydantic de tool args (features 34-39).

Destrava: feature 41 (`tool_group_cache` consome o `state_payload` via service desta feature), feature 33 (`tool_loader_dispatcher` usa `find_active_recent_exchanges` para context window e `set_state` para sinalizar `awaiting_*`), feature 51 (cleanup job percorre `state_updated_at`/`last_message_at`/`status`+`updated_at` do debate; consome helpers `is_state_expired`).

---

## Referência nos Specs

- CLAUDE.md: "DDD incremental — slice CRUD simples → `domain/<entity>.py` (dataclass) + `repository.py` + `mapper.py` + `service.py`; promover quando emergir invariante real"; "Convenções de nomenclatura — sufixos `Service`, `Repository`, `Mapper`, sem sufixo na entidade"; "Service não comita; entrypoint owns UoW"
- prd.md: [§5.6.5 Estado da conversa e continuidade](../../prd.md#565-estado-da-conversa-e-continuidade) — máquina de estado, sliding window, TTLs default; [§5.6.1 Linguagem natural + function calling](../../prd.md#561-linguagem-natural--function-calling) — `state_payload` armazena cache do grupo (ponto de contato com feature 41)
- schema.md: [`conversation_session`](../../schema.md#conversation_session) — todas as colunas relevantes já existem (`telegram_user_id PK`, `state`, `state_payload JSON`, `recent_exchanges JSON`, `state_updated_at`, `last_message_at`); invariante "PK + estado idle ↔ state_payload null"
- tools.md: §2.4 "Cache de classificação" — `recent_exchanges` é o context window que o orchestrator (feature 33) usa em decisões de pular pro Turno 2
- use_cases.md: §5 ("Conversação cotidiana"); §7 ("Job de cleanup das sessões expiradas a cada 5min" — consumidor das helpers desta feature)

---

## Arquivos Envolvidos

**Criar:**

- `polaris/conversation/domain/__init__.py` (vazio)
- `polaris/conversation/domain/conversation_session.py`:
  - dataclass `Exchange(user: str, bot: str, ts: datetime)` — frozen value object
  - dataclass `ConversationSession`:
    - campos: `telegram_user_id: int`, `state: ConversationState`, `state_payload: dict | None`, `recent_exchanges: list[Exchange]`, `state_updated_at: datetime`, `last_message_at: datetime`
    - método `transition_to(self, state, payload, *, now)`: muta `state`, `state_payload`, `state_updated_at`, `last_message_at`
    - método `reset_to_idle(self, *, now)`: chama `transition_to(idle, None, now)`
    - método `append_exchange(self, user, bot, *, now)`: cria `Exchange(user, bot, ts=now)`, append, trim FIFO ao MAX_RECENT_EXCHANGES, atualiza `last_message_at` (não `state_updated_at`)
    - método `is_state_expired(self, *, now, ttl=STATE_TTL) -> bool`: false se `state == idle`; senão compara `now - state_updated_at > ttl`
    - método `is_recent_exchanges_expired(self, *, now, ttl=RECENT_EXCHANGES_TTL) -> bool`: compara `now - last_message_at > ttl`
    - `__post_init__` valida invariante "state != idle ⇒ state_payload != None" — exceto durante construção parcial pelo Mapper. Solução: validação opcional via flag `_skip_invariant=False` ou validar só se `state_payload` é explicitly `None` E `state != idle`
- `polaris/conversation/domain/exceptions.py`:
  - `ConversationDomainError(Exception)`
  - `InvalidConversationStateError(ConversationDomainError)` — viola invariante state/payload
- `polaris/conversation/mapper.py`:
  - `ConversationSessionMapper(Mapper[ConversationSessionModel, ConversationSession])`
  - `to_entity`: ler `state_payload` JSON → dict, `recent_exchanges` JSON → list[Exchange] (parsing do timestamp ISO)
  - `to_model`: serializar `Exchange.ts` em ISO8601 string; `state_payload` direto em JSON
- `polaris/conversation/repository.py`:
  - `ConversationSessionRepository(session)` com:
    - `find_by_user(telegram_user_id) -> ConversationSession | None`
    - `save(session_entity) -> ConversationSession` — upsert por PK `telegram_user_id`
    - `delete_by_user(telegram_user_id) -> None`
- `polaris/conversation/service.py`:
  - `MAX_RECENT_EXCHANGES: int = 10`
  - `STATE_TTL: timedelta = timedelta(minutes=30)`
  - `RECENT_EXCHANGES_TTL: timedelta = timedelta(hours=2)`
  - `DEBATE_MAX_DURATION: timedelta = timedelta(hours=24)` — consumido por feature 51
  - `ConversationSessionService(session)`:
    - `get_or_create(uid, *, now) -> ConversationSession` — cria com `state=idle`, `state_payload=None`, `recent_exchanges=[]`, timestamps em `now`
    - `set_state(uid, *, state, payload, now)` — inclui validação "state != idle ⇒ payload obrigatório"
    - `reset_to_idle(uid, *, now)`
    - `append_exchange(uid, *, user, bot, now)` — sem reset de `state_updated_at`
    - `find_active_state(uid, *, now) -> ConversationSession | None` — retorna a sessão **somente se `state != idle` E não expirou via state_ttl**; senão `None`
    - `find_active_recent_exchanges(uid, *, now) -> list[Exchange]` — retorna `recent_exchanges` se `last_message_at` dentro do TTL; senão `[]`
- `tests/unit/conversation/__init__.py`
- `tests/unit/conversation/test_domain.py`:
  - exchange roundtrip; transition_to / reset_to_idle / append_exchange / trim FIFO; is_state_expired / is_recent_exchanges_expired; invariante state/payload
- `tests/unit/conversation/test_service_logic.py` (sem DB — usa mock de repo):
  - find_active_state retorna None se idle ou expirado; find_active_recent_exchanges retorna [] se expirado
- `tests/integration/conversation/__init__.py`
- `tests/integration/conversation/test_repository.py`:
  - find_by_user None / persisted; save round-trip preservando recent_exchanges JSON; delete_by_user
- `tests/integration/conversation/test_service.py`:
  - get_or_create idempotent; set_state com payload nulo levanta; append_exchange persiste e tritura window > 10
  - find_active_state filtra idle e expirado
- `tests/integration/conversation/test_legacy_compat.py`:
  - funções legacy `get_or_create_session/set_state/reset_to_idle/is_expired` continuam delegando ao service e produzindo mesmo resultado de antes

**Modificar:**

- `polaris/conversation/__init__.py`:
  - Manter exports existentes (`get_or_create_session`, `set_state`, `reset_to_idle`, `is_expired`, `DEFAULT_TTL`) — agora wrappers finos sobre `ConversationSessionService`
  - Adicionar exports novos: `ConversationSessionService`, `ConversationSession`, `Exchange`, `STATE_TTL`, `RECENT_EXCHANGES_TTL`, `MAX_RECENT_EXCHANGES`, `DEBATE_MAX_DURATION`
  - **Deprecar** uso de `is_expired(row, ttl=...)` em código novo (manter pra compat); novo código chama `service.find_active_state` ou domain `entity.is_state_expired`
- `polaris/bot/handlers/file_handler.py`, `polaris/bot/handlers/callback_handler.py`:
  - **Não modificar funcionalmente.** As funções legacy preservam contrato; só verificar que tests da feature 25 continuam passando após o swap-out interno
- `tests/integration/bot/...` (existentes da feature 25):
  - **Não modificar.** Devem continuar passando (regressão zero)

**Não modificar:**

- `polaris/db/models/conversation_session.py` — schema já completo; sem migration
- `migrations/` — sem mudança de schema

---

## Critérios de Aceitação

**Domain `ConversationSession`**

- [ ] Aggregate em `polaris/conversation/domain/conversation_session.py` como dataclass (sem Pydantic)
- [ ] `Exchange` é frozen dataclass com `user: str`, `bot: str`, `ts: datetime`
- [ ] `transition_to(state, payload, *, now)` muta atributos; valida que `state != idle ⇒ payload is not None` levantando `InvalidConversationStateError` (ou aceita `payload=None` quando `state=idle`)
- [ ] `reset_to_idle(*, now)` é idempotente
- [ ] `append_exchange(user, bot, *, now)` cria `Exchange`, append, e **se `len(recent_exchanges) > MAX_RECENT_EXCHANGES` → trim FIFO** (descarta os mais antigos)
- [ ] `append_exchange` atualiza **apenas** `last_message_at`; não toca em `state_updated_at`
- [ ] `is_state_expired(*, now, ttl)`: retorna `False` quando `state == idle` (idle não expira); retorna `True` quando `now - state_updated_at > ttl`
- [ ] `is_recent_exchanges_expired(*, now, ttl)`: retorna `True` quando `now - last_message_at > ttl`
- [ ] **Domain não importa** SQLAlchemy, Pydantic, LangChain — Python puro

**Mapper `ConversationSessionMapper`**

- [ ] `to_entity(model)` converte `recent_exchanges` JSON → `list[Exchange]` parsing do `ts` ISO8601 (timezone-aware UTC)
- [ ] `to_model(entity, row=None)` serializa `Exchange.ts` em ISO8601 com sufixo Z; quando `row=None` cria `ConversationSessionModel`; quando `row=existing` preserva `telegram_user_id` (PK)
- [ ] Roundtrip preserva `state`, `state_payload`, `recent_exchanges` (lista de exchanges com mesmo conteúdo)

**Repository `ConversationSessionRepository`**

- [ ] `find_by_user(uid)` retorna `None` quando não existe; entidade quando existe
- [ ] `save(entity)` persiste — usa upsert por PK `telegram_user_id` (helper `upsert` de feature 04 ou `session.merge` — escolher consistente com slice `cards/`/`expenses/`)
- [ ] `delete_by_user(uid)` remove a linha
- [ ] Repository **não tem regra de negócio** — só converte ORM↔entidade via mapper
- [ ] Repository não comita

**Service `ConversationSessionService`**

- [ ] `get_or_create(uid, *, now)`: se existe → retorna; senão cria com defaults (`state=idle`, `state_payload=None`, `recent_exchanges=[]`, `state_updated_at=now`, `last_message_at=now`) e persiste
- [ ] `set_state(uid, *, state, payload, now)`: rejeita `state!=idle` com `payload=None` levantando `InvalidConversationStateError`; persiste a transição
- [ ] `reset_to_idle(uid, *, now)`: força `state=idle`, `payload=None`, ambos timestamps
- [ ] `append_exchange(uid, *, user, bot, now)`: persiste — trim FIFO ao MAX
- [ ] `find_active_state(uid, *, now)`:
  - retorna `None` se sessão não existe
  - retorna `None` se `state == idle`
  - retorna `None` se `is_state_expired(now)` (cleanup job da feature 51 é o responsável por limpar — esta API só filtra)
  - retorna a entidade caso contrário
- [ ] `find_active_recent_exchanges(uid, *, now)`:
  - retorna `[]` se sessão não existe
  - retorna `[]` se `is_recent_exchanges_expired(now)`
  - retorna `recent_exchanges` da entidade caso contrário
- [ ] Service **não comita** — entrypoint do CLI/bot/job é responsável

**Compatibilidade com feature 25 (regressão zero)**

- [ ] `get_or_create_session(session, uid)` (function module-level) continua retornando o `ConversationSessionModel` com mesmos campos populados, **OU** os call sites são adaptados para usar a entidade — escolher manter Model nos call sites legacy para não tocar `bot/handlers/`. Implementação: a função legacy ainda retorna o Model lendo via `session.get(ConversationSessionModel, uid)` após service.get_or_create persistir
- [ ] `set_state(session, uid, *, state, payload, now)` (legacy) — comportamento idêntico (toca `state_updated_at` E `last_message_at`)
- [ ] `reset_to_idle(session, uid, *, now)` (legacy) idempotente, mesmo resultado
- [ ] `is_expired(row, *, now, ttl=DEFAULT_TTL)` (legacy) preserva semântica — `False` se idle; `True` se `now - state_updated_at > ttl`
- [ ] `DEFAULT_TTL` permanece exportado com valor `timedelta(minutes=30)`
- [ ] Toda `tests/integration/bot/...` (feature 25) **passa sem alteração**

**Constantes públicas**

- [ ] `STATE_TTL = timedelta(minutes=30)`
- [ ] `RECENT_EXCHANGES_TTL = timedelta(hours=2)`
- [ ] `MAX_RECENT_EXCHANGES = 10`
- [ ] `DEBATE_MAX_DURATION = timedelta(hours=24)`
- [ ] Re-exportadas de `polaris.conversation`

**Tests (unit, sem DB)**

- [ ] `test_exchange_is_frozen`
- [ ] `test_session_transition_to_state`
- [ ] `test_session_transition_to_idle_clears_payload`
- [ ] `test_session_transition_to_non_idle_requires_payload`
- [ ] `test_session_reset_to_idle_is_idempotent`
- [ ] `test_session_append_exchange_appends_and_trims`
- [ ] `test_session_append_exchange_does_not_touch_state_updated_at`
- [ ] `test_is_state_expired_false_when_idle`
- [ ] `test_is_state_expired_true_when_past_ttl`
- [ ] `test_is_state_expired_false_when_within_ttl`
- [ ] `test_is_recent_exchanges_expired_compares_last_message_at`

**Tests (integration, SQLite efêmero)**

- [ ] `test_repository_find_by_user_returns_none`
- [ ] `test_repository_save_roundtrip_preserves_recent_exchanges`
- [ ] `test_repository_save_persists_state_payload_json`
- [ ] `test_repository_delete_by_user`
- [ ] `test_service_get_or_create_idempotent`
- [ ] `test_service_set_state_persists`
- [ ] `test_service_set_state_rejects_non_idle_without_payload`
- [ ] `test_service_append_exchange_trims_to_max`
- [ ] `test_service_find_active_state_filters_idle`
- [ ] `test_service_find_active_state_filters_expired`
- [ ] `test_service_find_active_recent_exchanges_filters_expired`
- [ ] `test_legacy_get_or_create_session_compat`
- [ ] `test_legacy_set_state_compat`
- [ ] `test_legacy_is_expired_compat`
- [ ] Toda `tests/integration/bot/test_*.py` da feature 25 passa sem alteração

**Convenções**

- [ ] Code em inglês
- [ ] Slice `polaris/conversation/` segue layout DDD: `domain/`, `mapper.py`, `repository.py`, `service.py`
- [ ] Domain não importa `polaris.db`, `sqlalchemy`, `pydantic`
- [ ] Repository não tem `if/else` de regra de negócio
- [ ] Service não chama `session.execute` / `session.add` / `session.commit` direto
- [ ] `loguru` em logs — sem `print`
- [ ] `pytest tests/unit/conversation tests/integration/conversation tests/integration/bot` passa
- [ ] `pytest` (suíte completa) passa
- [ ] `ruff check polaris tests` passa

---

## Fora do Escopo

- **Cleanup job** das sessões expiradas — feature [`51_session_cleanup_job`](../51_session_cleanup_job/spec.md). Esta feature 40 expõe `is_state_expired`/`find_active_state`; o job consome.
- **Notificação ao usuário em expiração** — feature [`51_session_cleanup_job`](../51_session_cleanup_job/spec.md). PRD §5.6.5 "Notificação na expiração" é responsabilidade do scheduler, não do service.
- **Cache do grupo de tools** em `state_payload` — feature [`41_tool_group_cache`](../41_tool_group_cache/spec.md). Esta feature 40 não interpreta o conteúdo de `state_payload` — é dict opaco.
- **Orquestrador (turno LLM)** — feature [`33_tool_loader_dispatcher`](../33_tool_loader_dispatcher/spec.md). Aqui só APIs de leitura/escrita; orchestrator monta context injetando `find_active_recent_exchanges`.
- **`debate_session.updated_at` max-duration job (24h)** — coluna existe; o job (feature 51) percorre direto. Não há helper aqui pra debate.
- **Estado distribuído / multi-process** — single-container, single-user; não há concorrência. Caso futuro multi-tenant exija, abre questão de locks.
- **Persistência de exchanges com mídia** (anexo, áudio transcrito). MVP guarda só strings (`user: str`, `bot: str`); IDs de arquivo Telegram não são history-relevant.
- **Schema migration** — todas as colunas necessárias já existem (feature 03); sem migration nova.
- **Sliding window > 10** — fixo em MVP; promover a config se ficar pequeno na prática.
- **Detecção semântica de fim de conversa** ("esquece", "muda de assunto") — PRD §5.6.5 cita como detecção opcional; fora do MVP. Reset explícito é via API.
- **`recent_exchanges` truncation por token count** — limite é por contagem de pares (10), não por tokens. LLM context já é limitado em feature 33.
