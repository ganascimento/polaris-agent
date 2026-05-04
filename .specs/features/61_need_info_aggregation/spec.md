# Feature 61 — need_info_aggregation

## Objetivo

Implementar a **agregação de `missing_info` entre rodadas** ([PRD §6.4.5](../../prd.md#645-pergunta-ao-usuário-entre-rodadas)): orquestrador, ao final de R1 (e potencialmente entre R2/R3), agrega os campos `missing_info` das 3 mensagens dos agentes:

- **2+ agentes** pediram o **mesmo dado** (ou variações próximas) → orquestrador **pausa** o debate, formula **uma única pergunta** consolidada e envia ao usuário no Telegram. Persiste estado em `debate_session` (`status = paused_awaiting_user`, `pending_question = {...}`) e marca `conversation_session.state = awaiting_debate_answer`.
- **1 agente só** pediu → segue sem perguntar; o juiz determinístico (feature 63) gera `caveat` na resposta final.

Quando o usuário responde via Telegram, o orquestrador injeta a resposta no `Snapshot.user_supplied_context` (`Snapshot.with_user_context(question, answer)`) — o snapshot original permanece imutável; apenas `user_supplied_context` cresce.

Esta feature implementa **três peças disjuntas**:

1. **Domain service** `MissingInfoAggregator`: puro Python. Recebe `tuple[AgentMessage, ...]`, retorna `MissingInfoOutcome` (`pause | continue_with_caveat | no_missing_info`).
2. **Application service** integrado em `DebateService.aggregate_after_round` — pausa debate (persistência em `debate_session` + `conversation_session`) ou retorna decisão de continuar.
3. **Aplicação na resposta do usuário**: `DebateService.resume_with_user_answer` carrega debate pausado, injeta `user_supplied_context`, transiciona `status = running`.

A pergunta efetivamente enviada ao Telegram (texto formatado em pt-BR/en-US) é responsabilidade do controller (bot handler) que consome `pending_question` — fora do escopo desta feature, que entrega o **payload estruturado**. Persistência via `LangGraph checkpointer` (retomada após restart do container) é **feature 62**, fora do escopo aqui; essa feature usa apenas `debate_session` puro.

---

## Referência nos Specs

- prd.md: §6.4.5 (785–798 — agregação, "uma única pergunta consolidada", "apenas o orquestrador conversa com o usuário"), §6.4.1 (705–745 — `missing_info` obrigatório quando `stance=need_info`), §6.4.6 (799–809 — "todos os agentes pedem a mesma informação em R1" → orquestrador pergunta antes de R2; "usuário não responde" → juiz roda com dados existentes + ressalva)
- schema.md: `debate_session.status` enum (`running | paused_awaiting_user | completed | abandoned`); `debate_session.pending_question JSON`; `conversation_session.state` enum (`awaiting_debate_answer`).
- tools.md: nenhuma — interna do orquestrador.
- use_cases.md: §6 ("Pausa do debate em need_info agregado por ≥ 2 agentes; pergunta no chat", "Casos degenerados — usuário não responde / todos pedem a mesma info")

---

## Arquivos Envolvidos

**Criar:**

- `polaris/debate/domain/services/missing_info_aggregator.py`:
  - `@dataclass(frozen=True) class AggregatedQuestion`: `topic: str` (chave normalizada do tópico, ex.: `"intended_horizon"`); `requesting_agents: tuple[AgentName, ...]`; `original_phrasings: tuple[str, ...]` (textos brutos como vieram dos agentes — preserva fidelidade pra construção da pergunta natural posterior).
  - `@dataclass(frozen=True) class MissingInfoOutcome`:
    - `kind: Literal["pause", "continue_with_caveat", "no_missing_info"]`.
    - `pause_question: AggregatedQuestion | None` — preenchido só se `kind == "pause"`.
    - `solo_requests: tuple[AggregatedQuestion, ...]` — quando `kind == "continue_with_caveat"`, lista de perguntas pedidas por exatamente 1 agente (carrega para o juiz determinístico gerar caveat depois).
  - `class MissingInfoAggregator`:
    - `aggregate(self, messages: tuple[AgentMessage, ...]) -> MissingInfoOutcome`:
      - Coleta todos os `(agent, info_text)` de `m.missing_info`.
      - Normaliza cada `info_text` via `_normalize(text)`: lowercase, strip punctuation, ordena tokens (Python sorted), retorna string `"horizon investment user"` (ordem alfabética).
      - Agrupa por **chave de tópico** = `_topic_key(normalized)`: primeiros N tokens significativos (excluir stopwords mínimas: `the, a, an, is, of, for, in, on, with, your, my`); top 3 tokens ordenados.
      - Se algum tópico tem `len(requesting_agents) >= 2` → escolhe **um** (o de mais agentes; tie-break: ordem alfabética da chave) e retorna `MissingInfoOutcome(kind="pause", pause_question=...)`.
      - Se nenhum tópico tem ≥ 2 mas há tópicos com 1 agente → `kind="continue_with_caveat"`, `solo_requests=tuple(...)`.
      - Se nenhum agente pediu nada → `kind="no_missing_info"`.
- `polaris/debate/service.py` (modificar): adicionar métodos:
  - `DebateService.aggregate_after_round_1(self, *, debate_id: str, conversation_service: ConversationSessionService) -> MissingInfoOutcome`:
    - Carrega debate; raise `ValueError` se `r1_messages` vazia.
    - Reidrata r1, executa `MissingInfoAggregator().aggregate(r1)`.
    - Se `kind == "pause"`:
      - `debate.status = DebateStatus.paused_awaiting_user`.
      - `debate.pending_question = {"topic": ..., "requesting_agents": [...], "original_phrasings": [...], "round": 1}`.
      - `self._repo.save(debate)`.
      - `conversation_service.set_state(debate.telegram_user_id, state=ConversationState.awaiting_debate_answer, payload={"debate_id": debate.id}, now=now)`.
      - **Invariante:** ao pausar, qualquer outro debate do mesmo `telegram_user_id` em `paused_awaiting_user` é transicionado para `abandoned` (regra do schema; aplicar via `DebateSessionRepository.abandon_other_paused_for_user`).
    - Retorna o outcome.
  - `DebateService.resume_with_user_answer(self, *, debate_id: str, answer: str, conversation_service: ConversationSessionService) -> None`:
    - Carrega debate; raise `ValueError` se `status != paused_awaiting_user` ou `pending_question is None`.
    - Reconstrói `question_text` a partir de `pending_question.original_phrasings[0]` (string mais representativa; pode ser concatenação `"; ".join(phrasings)`).
    - `debate.snapshot = debate.snapshot.with_user_context(question_text, answer)`.
    - `debate.status = DebateStatus.running`.
    - `debate.pending_question = None`.
    - `self._repo.save(debate)`.
    - `conversation_service.reset_to_idle(debate.telegram_user_id, now=now)`.
- `polaris/debate/repository.py` (modificar): adicionar:
  - `DebateSessionRepository.abandon_other_paused_for_user(self, *, telegram_user_id: int, except_debate_id: str) -> int` — UPDATE em todos os debates `paused_awaiting_user` desse usuário (exceto o `except_debate_id`) para `abandoned`. Retorna count.
- `tests/integration/debate/test_missing_info_aggregator.py` — cobertura conforme critérios.
- `tests/integration/debate/test_debate_service_pause_resume.py` — cobertura de aggregate_after_round_1 + resume_with_user_answer.

**Modificar:**

- `polaris/debate/__init__.py` — re-exportar `MissingInfoAggregator`, `MissingInfoOutcome`, `AggregatedQuestion`.

---

## Critérios de Aceitação

**MissingInfoAggregator — domain:**

- [ ] Mensagens com `missing_info=()` são ignoradas (não geram entry).
- [ ] **Normalização:** `_normalize("What's your investment horizon?")` produz string com tokens alfabeticamente ordenados, lowercase, sem pontuação. Tokens de stopwords (`the, a, an, is, of, for, in, on, with, your, my`) removidos.
- [ ] **Agrupamento por chave de tópico:** chave é os top-3 tokens significativos ordenados alfabeticamente (ex.: `"horizon investment time"`).
- [ ] **2+ agentes pedindo o mesmo tópico** → `kind="pause"`. Verificável: 3 mensagens onde 2 agentes têm `missing_info=["What is your investment horizon?"]` (variações: "investment horizon?" / "horizon for the investment" → mesma chave). Resultado: `pause_question.requesting_agents == (conservative, investments)` ou similar.
- [ ] **1 agente só** pedindo → `kind="continue_with_caveat"`, `solo_requests` populado.
- [ ] **3 agentes pedindo a mesma coisa** → `kind="pause"`, `requesting_agents` tem 3 elementos.
- [ ] **2 tópicos diferentes, ambos com 2+ agentes** → escolhe um determinístico (mais agentes; tie-break: ordem alfabética da chave). Outros tópicos não viram `solo_requests` (ficam ignorados; o juiz só recebe a pausa principal).
- [ ] **Pausa + solos**: 1 tópico com ≥2 agentes + 1 tópico com 1 agente → `kind="pause"`. Os solos são **descartados** (a pausa toma prioridade); o juiz não recebe `solo_requests` quando `kind="pause"`.
- [ ] `original_phrasings` preserva os textos brutos exatamente como vieram (com ordem de inserção pelos agentes em ordem fixa Conservador → QoL → Investimentos).
- [ ] `kind="no_missing_info"` quando nenhum agente em `messages` tem `missing_info`.

**DebateService.aggregate_after_round_1 — application:**

- [ ] Levanta `ValueError` quando `debate.r1_messages` é `None` ou vazio.
- [ ] Quando `outcome.kind == "pause"`:
  - `debate.status` muda para `paused_awaiting_user`.
  - `debate.pending_question` é dict com chaves `topic`, `requesting_agents` (lista de strings — `agent.value`), `original_phrasings` (lista de strings), `round` = 1.
  - `conversation_session.state` muda para `awaiting_debate_answer` com `state_payload = {"debate_id": <debate_id>}`.
  - `state_updated_at` e `last_message_at` atualizados via `set_state(..., now=now)`.
- [ ] Quando `outcome.kind != "pause"`:
  - `debate.status` permanece `running`.
  - `debate.pending_question` permanece `None`.
  - `conversation_session.state` **não** é alterada.
- [ ] Não chama `session.commit()`.
- [ ] `abandon_other_paused_for_user` é chamado quando outro debate `paused_awaiting_user` do mesmo usuário existe — outro debate vira `abandoned`. Invariante do schema preservada.

**DebateService.resume_with_user_answer — application:**

- [ ] Levanta `ValueError` quando `debate.status != paused_awaiting_user` ou `pending_question is None`.
- [ ] `debate.snapshot.user_supplied_context.entries` ganha 1 entry `(question_text, answer)`. Snapshot original (decision_request, cashflow_projection, etc.) **inalterado** — só `user_supplied_context` cresce.
- [ ] `debate.status` muda para `running`.
- [ ] `debate.pending_question` muda para `None`.
- [ ] `conversation_session.state` é resetado para `idle` via `reset_to_idle`.
- [ ] Round-trip: snapshot reidratado preserva `user_supplied_context.entries`.

**Persistência (round-trip):**

- [ ] `debate.pending_question` round-trips via `repository.load` (já é JSON nativo).
- [ ] `debate.status` round-trips (enum string).
- [ ] `conversation_session.state_payload` round-trips com `{"debate_id": ...}`.

**Testes (LLM mockado / aggregator é puro):**

- [ ] Testes do aggregator são **unit** (sem DB) em `tests/unit/debate/test_missing_info_aggregator.py`:
  - `test_no_missing_info_returns_no_missing_info`.
  - `test_single_agent_request_returns_continue_with_caveat`.
  - `test_two_agents_same_topic_returns_pause`.
  - `test_three_agents_same_topic_returns_pause_with_three_requesters`.
  - `test_normalization_handles_variations` — `"What is your investment horizon?"` e `"investment horizon for the user"` agrupam.
  - `test_normalization_strips_punctuation`.
  - `test_normalization_lowercase`.
  - `test_normalization_strips_stopwords`.
  - `test_two_topics_both_with_two_agents_picks_one_deterministic` — verifica tie-break (mais agentes; depois alfabética).
  - `test_pause_takes_priority_over_solo_requests`.
  - `test_original_phrasings_preserved_in_order`.
- [ ] Testes da service (integration) em `tests/integration/debate/test_debate_service_pause_resume.py`:
  - `test_aggregate_after_round_1_pauses_when_two_agents_match`.
  - `test_aggregate_after_round_1_does_not_pause_with_solo_request`.
  - `test_aggregate_after_round_1_persists_pending_question`.
  - `test_aggregate_after_round_1_sets_conversation_state_to_awaiting_debate_answer`.
  - `test_aggregate_after_round_1_abandons_other_paused_debates_for_same_user`.
  - `test_aggregate_after_round_1_raises_when_r1_missing`.
  - `test_resume_with_user_answer_injects_into_user_context`.
  - `test_resume_with_user_answer_resets_status_to_running`.
  - `test_resume_with_user_answer_resets_conversation_to_idle`.
  - `test_resume_with_user_answer_raises_when_not_paused`.
  - `test_resume_with_user_answer_raises_when_no_pending_question`.

---

## Fora do Escopo

- R1 paralela — feature 58.
- R2 sequencial — feature 59.
- R3 condicional — feature 60.
- **Checkpointer LangGraph + retomada após restart** — feature 62. Esta feature já persiste o estado completo em `debate_session`; o checkpointer adiciona persistência adicional via LangGraph para o grafo em si.
- Texto natural da pergunta enviada ao Telegram (formatação user-facing em pt-BR/en-US) — responsabilidade do controller (bot handler) que consome `pending_question`. Esta feature entrega só o payload estruturado.
- Aggregation **entre** R2 e R3 — fora do MVP. R2 não pausa por `missing_info`; só R1 pausa. Justificativa: `[§6.4.6](../../prd.md#646-casos-degenerados-comportamento-esperado)` foca em "todos pedem a mesma info em R1"; R2 já tem contexto de R1 + missing_info do orquestrador. Se R2 pedir info, vira caveat no juiz.
- Embeddings semânticos para agrupar `missing_info` — MVP usa normalização token-based simples (lowercase + sort + strip stopwords + top 3 tokens). Se em uso real o agrupamento ficar ruidoso, calibrar threshold ou trocar por embeddings depois (registrar em `notes.md` se virar problema).
- `polaris run` e wiring do bot pra consumir `awaiting_debate_answer` — bot handler já existe (feature 40, 51); esta feature só seta o `state` e `pending_question`. Hookagem efetiva no `bot/handler` via roteamento do estado fica para a feature do orquestrador final (não há feature dedicada — implícita em 62/65 quando o ciclo for end-to-end).
- Caso de uso "usuário não responde" (timeout) — coberto por feature 51 (session_cleanup_job) que marca o debate como `abandoned` por TTL.
- Tool `evaluate_purchase` que dispara debate via chat — feature 38 (depende de 65).
- Juiz determinístico que consome `solo_requests` para gerar caveats — feature 63.
