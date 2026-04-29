# Feature 41 — tool_group_cache

## Objetivo

Entregar o **cache do grupo de tools** classificado pelo orquestrador em `conversation_session.state_payload` (PRD §5.6.1, tools.md §2.4). Sem este cache, o Turno 1 (classificação leve do grupo) reroda em todo turno do mesmo follow-up — consome ~200 tokens repetidamente para uma intenção que já foi resolvida. Com cache, follow-ups dentro de uma mesma sessão pulam direto pro Turno 2 reutilizando o grupo previamente classificado.

A feature entrega:

1. **Convenção de payload no `state_payload`.** Quando o orquestrador (feature 33) classifica que a mensagem do usuário pertence ao grupo `expenses` (por exemplo), grava `{"tool_group": "expenses", "classified_at": <iso8601>}` em `state_payload` da `conversation_session`. A chave `tool_group` é namespace-disjunta dos payloads que feature 25 já usa (`{"flow": "...", "data": {...}}` para fluxos de ingestão).
2. **API de cache.** `polaris/conversation/tool_group_cache.py`:
   - `set_cached_group(service, telegram_user_id, group, *, now)` — grava `tool_group` em `state_payload` da sessão **sem alterar `state`** (estado da sessão segue `idle` pra usuário em conversa fluindo; cache é metadata ortogonal). Entry-point chama isso depois do Turno 1.
   - `get_cached_group(service, telegram_user_id, *, now) -> str | None` — retorna o grupo cacheado se (a) `state_payload.tool_group` existe E (b) cache não expirou (TTL 30min, alinhado com `STATE_TTL` da feature 40). Senão retorna `None`.
   - `clear_cached_group(service, telegram_user_id, *, now)` — remove a chave `tool_group` do `state_payload` (preserva outras chaves se houverem).
3. **Reset do cache.**
   - **Reset explícito ao voltar pra `idle` por reset semântico** (PRD §5.6.1): a `set_state(idle, payload=None)` zera o `state_payload`, naturalmente limpando o cache. **Comportamento já existe na feature 40** (`reset_to_idle` zera `state_payload`).
   - **Reset por TTL de 30min** (PRD §5.6.1, alinhado com `STATE_TTL`): se a sessão expirou (`is_state_expired`), `get_cached_group` retorna `None` mesmo que `state_payload.tool_group` exista no banco. Cleanup físico fica a cargo da feature 51 (cleanup job).
   - **Reset por mudança de fluxo** (PRD §5.6.1 implícito): quando feature 33 detecta intenção pertencente a outro grupo, chama `set_cached_group` com novo grupo — sobrescreve.
4. **Cobertura para coexistência com fluxos de ingestão (feature 25).** Os handlers da feature 25 já usam `state_payload` para guardar `{flow: "delta_ambiguous", ...}` durante confirmações inline. Esta feature 41 garante que `set_cached_group` **não destrói** esses payloads — preserva chaves existentes (merge, não replace). Recíproco: quando feature 25 chama `set_state(awaiting_confirmation, payload={flow: ...})`, o `tool_group` cacheado é apagado (`set_state` substitui o payload todo) — e isso é desejável: ao entrar em fluxo de confirmação, o grupo não vale mais.
5. **TTL alinhado com `STATE_TTL`.** O cache vive **dentro** do `state_payload` da `conversation_session`, então herda automaticamente o TTL de `state_updated_at`. Ainda assim a feature expõe `TOOL_GROUP_CACHE_TTL = STATE_TTL` (alias), pra deixar explícito que a regra é a mesma. Trocar pra TTL diferente (ex.: 10min) seria possível, mas o PRD §5.6.1 fixa em "default 30 min" — alinhamos com o TTL do estado.
6. **Set de grupos válidos.** `VALID_TOOL_GROUPS = frozenset({"expenses", "cards", "forecasts", "alerts", "analysis", "system"})` — exatamente os 6 grupos do tools.md §3. `set_cached_group` rejeita valores fora do conjunto com `ValueError`.

Decisões deliberadas:

- **Cache mora em `state_payload`, não numa coluna nova.** PRD §5.6.1 explicita: "o grupo classificado pra mensagem fica em `conversation_session.state_payload` e é reusado". Schema.md já tem a coluna JSON; sem migration. Adicionar coluna nova seria over-engineering pro MVP.
- **`set_cached_group` preserva outras chaves do payload** via merge dict (`new_payload = {**(existing or {}), "tool_group": group, "classified_at": now.isoformat()}`). Caso a feature 25 esteja num fluxo de ingestão, o grupo cacheado coexiste com `flow` (e ambos são relevantes). Mas geralmente, **os dois mundos são disjuntos**: fluxo de ingestão é `state != idle`; cache de grupo só faz sentido em `state == idle`. A regra de merge cobre o edge case sem forçar disjunção.
- **`get_cached_group` valida o tipo do valor.** Se `state_payload.tool_group` por algum motivo não é string (corruption, downgrade), retorna `None` + log warning. Defensivo na fronteira de JSON-deserialização (notes.md feature 19 — schema permissivo).
- **`set_cached_group` não muda `state` nem `state_updated_at`.** Caso contrário um turno sem ação real (só classificação) refresharia o TTL infinitamente. Faz sentido: feature 33 chama `set_cached_group` no início de cada turno de Turno 1. Se isso refrescasse `state_updated_at`, o `recent_exchanges` (que tem TTL de 2h) e o estado (30min) acabariam sempre frescos enquanto o usuário só estivesse classificando — o que é literalmente o ponto do TTL: detectar inatividade. Atualizar **só** `last_message_at` (não `state_updated_at`) — isso já é responsabilidade de `service.append_exchange` chamada após o Turno 2; a feature 41 não toca em `last_message_at`.
- **Sem coluna `classified_at` separada** — o timestamp vai dentro do JSON pra futuro debugging, mas o TTL real é o `state_updated_at` da sessão. `classified_at` é puro registro.
- **API funcional, não OO.** `set_cached_group(service, uid, group, *, now)` é função pura de módulo, recebendo `service: ConversationSessionService` injetado. Razão: cache não tem invariantes próprias (tudo deriva de `state_payload`), não justifica classe nova.
- **Sem TTL próprio.** Bater o TTL do estado simplifica e é o que o PRD pede. Feature pode evoluir pra ter TTL próprio, mas MVP fica simples.

Esta feature **não** entrega: a classificação Turno 1 em si (responsabilidade de feature 33), o orquestrador completo (feature 33), tools (features 34-39), nem cache de meta-tools/system prompt.

Destrava: feature 33 (`tool_loader_dispatcher` consulta `get_cached_group` antes de invocar a meta-tool de classificação; chama `set_cached_group` depois).

---

## Referência nos Specs

- CLAUDE.md: "Convenções de código — code em inglês, sem comentários óbvios"; "Service não comita"; "Pydantic v2 obrigatório" (validação de tool group via Pydantic não justifica — `frozenset` literal é suficiente)
- prd.md: [§5.6.1 Linguagem natural + function calling](../../prd.md#561-linguagem-natural--function-calling) — "Cache do grupo de tools: o grupo classificado pra mensagem fica em `conversation_session.state_payload` e é reusado enquanto `state != idle`. Reset do grupo acontece (a) ao voltar pro `idle`, ou (b) quando `state_updated_at` expira o TTL (default 30 min) — o que vier primeiro"
- tools.md: [§2.4 Cache de classificação](../../tools.md#cache-de-classificação) — "Resultado da classificação cacheado por N turnos na `conversation_session.state_payload`"; [§3 Grupos](../../tools.md#3-grupos) — 6 nomes válidos
- schema.md: [`conversation_session.state_payload`](../../schema.md#conversation_session) — JSON column existente
- use_cases.md: §5 ("Conversação cotidiana" — todos os fluxos passam pela classificação de grupo no MVP)

---

## Arquivos Envolvidos

**Criar:**

- `polaris/conversation/tool_group_cache.py`:
  - `VALID_TOOL_GROUPS: frozenset[str] = frozenset({"expenses", "cards", "forecasts", "alerts", "analysis", "system"})`
  - `TOOL_GROUP_CACHE_TTL: timedelta = STATE_TTL` (re-export)
  - `def set_cached_group(service: ConversationSessionService, telegram_user_id: int, group: str, *, now: datetime) -> None`
  - `def get_cached_group(service: ConversationSessionService, telegram_user_id: int, *, now: datetime) -> str | None`
  - `def clear_cached_group(service: ConversationSessionService, telegram_user_id: int, *, now: datetime) -> None`
- `tests/unit/conversation/test_tool_group_cache.py` (sem DB — mocka service):
  - rejeita group fora de VALID_TOOL_GROUPS
  - get retorna None quando payload null
  - get retorna None quando payload sem chave tool_group
  - get retorna None quando expired
  - get retorna a string quando válido
  - clear preserva outras chaves do payload
- `tests/integration/conversation/test_tool_group_cache.py`:
  - set + get round-trip; set sobrescreve; clear remove só a chave; coexistência com `flow` em payload (feature 25 simulada)
  - cache expirado por TTL retorna None
  - reset_to_idle limpa o cache (regressão)

**Modificar:**

- `polaris/conversation/__init__.py`:
  - Re-exportar `set_cached_group`, `get_cached_group`, `clear_cached_group`, `VALID_TOOL_GROUPS`, `TOOL_GROUP_CACHE_TTL`

**Não modificar:**

- `polaris/db/models/conversation_session.py` — schema já tem `state_payload` JSON
- `migrations/` — sem alteração
- `polaris/conversation/service.py` — feature 41 consome o service como caller, não estende

---

## Critérios de Aceitação

**API de cache**

- [ ] `set_cached_group(service, uid, "expenses", now=...)` persiste `state_payload.tool_group = "expenses"` E `state_payload.classified_at = now.isoformat()`
- [ ] `set_cached_group(service, uid, "unknown", now=...)` levanta `ValueError` com mensagem incluindo `"unknown"` e a lista válida
- [ ] `set_cached_group` **não modifica** `state` da sessão (continua `idle` se estava `idle`); **não modifica** `state_updated_at` (TTL não é refrescado por cache hit)
- [ ] `set_cached_group` em sessão inexistente cria a sessão (delegando a `service.get_or_create`) com `state=idle` e `state_payload={"tool_group": ..., "classified_at": ...}`. **Validar** que isso não viola a invariante `state != idle ⇒ payload != None` — `state == idle` permite `payload != None` (invariante é unidirecional)
- [ ] `set_cached_group` quando `state_payload` já tem outras chaves: **merge** preservando as existentes
- [ ] `get_cached_group(service, uid, now=...)` retorna `"expenses"` quando cache válido
- [ ] `get_cached_group` retorna `None` quando sessão não existe
- [ ] `get_cached_group` retorna `None` quando `state_payload is None`
- [ ] `get_cached_group` retorna `None` quando `state_payload` não contém `tool_group`
- [ ] `get_cached_group` retorna `None` quando `state_payload.tool_group` não é string (defensivo)
- [ ] `get_cached_group` retorna `None` quando `is_state_expired(now)` — TTL idêntico ao do estado
- [ ] `clear_cached_group` remove `tool_group` E `classified_at` do payload, preservando outras chaves
- [ ] `clear_cached_group` em sessão inexistente é noop silencioso (não levanta)
- [ ] `clear_cached_group` quando o resultado é `state_payload == {}` deixa a chave **vazia** (não tenta forçar `None`); o invariante de `state==idle` permite `payload={}` (vazio é truthy distinto de `None` mas é válido)

**Coexistência com feature 25**

- [ ] Quando feature 25 chama `set_state(awaiting_confirmation, payload={"flow": "delta_ambiguous", "data": {...}})`, o `tool_group` cacheado é **substituído** (set_state usa replace, não merge — comportamento herdado da feature 40)
- [ ] Quando o usuário responde (feature 25 resolve via `reset_to_idle`), o cache também volta a vazio — comportamento já garantido por `reset_to_idle` da feature 40
- [ ] Caso degenerado: feature 41 grava `tool_group` enquanto há `flow` em payload (orquestrador classifica grupo no meio de um fluxo de confirmação) — `set_cached_group` **mergea** ao payload existente, mantendo `flow` E `tool_group` no mesmo dict. Edge raro mas suportado

**Constantes públicas**

- [ ] `VALID_TOOL_GROUPS` contém exatamente `{"expenses", "cards", "forecasts", "alerts", "analysis", "system"}` (6 elementos, conforme tools.md §3)
- [ ] `TOOL_GROUP_CACHE_TTL` é re-export de `STATE_TTL` (timedelta(minutes=30))
- [ ] Re-exportadas de `polaris.conversation`

**Tests (unit)**

- [ ] `test_set_cached_group_rejects_invalid`
- [ ] `test_get_cached_group_returns_none_when_session_missing`
- [ ] `test_get_cached_group_returns_none_when_payload_null`
- [ ] `test_get_cached_group_returns_none_when_no_tool_group_key`
- [ ] `test_get_cached_group_returns_none_when_value_not_string`
- [ ] `test_get_cached_group_returns_none_when_expired`
- [ ] `test_get_cached_group_returns_value_when_valid`
- [ ] `test_clear_cached_group_preserves_other_keys`
- [ ] `test_set_cached_group_does_not_touch_state_updated_at`

**Tests (integration)**

- [ ] `test_set_get_roundtrip`
- [ ] `test_set_overwrites_previous_group`
- [ ] `test_set_merges_with_existing_flow_payload` — payload `{"flow": "x", "data": {}}` + set "cards" → `{"flow": "x", "data": {}, "tool_group": "cards", "classified_at": "..."}`
- [ ] `test_clear_after_set` — após `clear`, `state_payload` não tem `tool_group` nem `classified_at`; outras chaves preservadas
- [ ] `test_get_returns_none_when_state_expired` — fixture popula `state_updated_at = now - 31min`; assert `get_cached_group(now=now) is None`
- [ ] `test_reset_to_idle_clears_cached_group` — chamada de `service.reset_to_idle` limpa o cache (efeito do `set_state(idle, payload=None)` da feature 40)
- [ ] `test_set_state_to_awaiting_replaces_cached_group` — `service.set_state(awaiting_confirmation, payload={"flow": "x"})` sobrescreve o payload (não preserva `tool_group`)

**Convenções**

- [ ] Code em inglês
- [ ] Sem `print`; `loguru` em warnings (defensive type check)
- [ ] Funções de módulo (não classe) — cache não tem invariante próprio
- [ ] Sem migration de schema
- [ ] `pytest tests/unit/conversation tests/integration/conversation` passa
- [ ] `pytest` (suíte completa) passa
- [ ] `ruff check polaris tests` passa

---

## Fora do Escopo

- **Tool loader / dispatcher** — feature [`33_tool_loader_dispatcher`](../33_tool_loader_dispatcher/spec.md). É o consumidor desta feature; chama `get_cached_group` antes do Turno 1 e `set_cached_group` depois.
- **Classificador de grupo (LLM)** — feature [`33_tool_loader_dispatcher`](../33_tool_loader_dispatcher/spec.md). Esta feature 41 não classifica nada; só persiste/lê.
- **Tools dos grupos** — features 34-39. Esta feature 41 só conhece o nome do grupo como string opaca (validada contra `VALID_TOOL_GROUPS`).
- **Coluna dedicada `tool_group`** — descartada; PRD §5.6.1 explicita que vai em `state_payload`. Sem migration.
- **TTL próprio diferente de STATE_TTL** — alinhado com PRD §5.6.1 default. Trocar pra menor (ex.: 10min) viraria mudança de contrato; PRD diz "default 30 min".
- **Cache cross-session / por usuário em multi-user** — single-user MVP; `telegram_user_id` é PK da `conversation_session`.
- **Cache LRU em memória** — aterrissaria se `state_payload` virar gargalo de escrita; SQLite single-writer torna a busca O(1) por PK; sem necessidade.
- **Métricas (cache hit/miss rate)** — útil pra calibração futura; pode ser adicionado quando feature 33 tiver telemetria. MVP fica sem.
- **Cleanup físico de cache expirado** — feature [`51_session_cleanup_job`](../51_session_cleanup_job/spec.md). O cleanup job já zera `state_payload` quando expira (`reset_to_idle`).
- **Cache do schema das tools de cada grupo** (token reuse). Diferente de cache de **classificação** — seria meta-cache de schemas. PRD não cita; fica fora.
