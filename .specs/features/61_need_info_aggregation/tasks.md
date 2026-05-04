# Tasks — Feature 61: need_info_aggregation

## Antes de Começar

Ler antes de escrever qualquer código:

- `CLAUDE.md` — convenções gerais; especificamente "Camadas — controller / service / domain / repository", "Notas práticas DDD" (Pydantic não é domínio; entidade dataclass pura) e "Glossário curto" (definição de Stance `need_info`).
- `.specs/features/61_need_info_aggregation/spec.md` — contrato e critérios.
- `.specs/features/58_debate_round_1/spec.md` — `r1_messages` é populado por essa feature.
- `.specs/features/40_conversation_session_state/spec.md` (se existir) — pattern de transição de `state` em `conversation_session`.
- `.specs/prd.md` §6.4.5 (785–798), §6.4.1 (705–745), §6.4.6 (799–809).
- `.specs/schema.md` linhas 167–205 (`conversation_session`, `debate_session`); linha 346 (UNIQUE parcial em `debate_session(telegram_user_id) WHERE status = 'paused_awaiting_user'`).
- `polaris/db/enums.py` — `DebateStatus`, `ConversationState`.
- `polaris/db/models/debate_session.py` — colunas `status`, `pending_question`.
- `polaris/debate/domain/agent_message.py` — `AgentMessage.missing_info`.
- `polaris/debate/domain/debate_session.py` — `inject_user_context` já existe.
- `polaris/debate/domain/snapshot.py` — `Snapshot.with_user_context` já existe.
- `polaris/debate/repository.py` — `DebateSessionRepository.save/load`; padrão de query por user_id.
- `polaris/conversation/service.py` — `ConversationSessionService.set_state/reset_to_idle`.
- `polaris/conversation/domain/conversation_session.py` — `ConversationState.awaiting_debate_answer`.
- `tests/integration/debate/_fake_agent.py` (feature 58) — não é estritamente necessário aqui (aggregator é puro).
- `.specs/notes.md` "Padrões reutilizáveis" — `updated_at` passado em values; cache em memória (não relevante aqui).

---

## Plano de Execução

3 grupos. **TDD aplica** — aggregator é unit-testável, service é integration-testável.

- **Grupo 1 (sequencial):** testes unit do aggregator + testes integration de `aggregate_after_round_1` e `resume_with_user_answer`. **Pausa para aprovação.**
- **Grupo 2 (sequencial após 1):** `MissingInfoAggregator` em `polaris/debate/domain/services/missing_info_aggregator.py`.
- **Grupo 3 (sequencial após 2):** `DebateService.aggregate_after_round_1` + `resume_with_user_answer` + `DebateSessionRepository.abandon_other_paused_for_user` + re-exports.

**Dependências:** features 53 (snapshot), 54 (agent_message_schema), 58 (debate_round_1), 40 (conversation_session_state), 07 (telegram). Todas `concluida`.

---

### Grupo 1 — Testes (one agent)

**Tarefa:** Escrever testes antes da implementação.

1. Criar `tests/unit/debate/test_missing_info_aggregator.py`:
   - Helpers locais: `_msg(agent, missing_info: list[str], stance="need_info")` para construir `AgentMessage` válida.
   - Testes:
     - `test_no_missing_info_returns_no_missing_info` — 3 mensagens com `missing_info=()`; `kind="no_missing_info"`.
     - `test_single_agent_request_returns_continue_with_caveat` — só Conservador tem missing_info; `kind="continue_with_caveat"`; `solo_requests` tem 1 entry.
     - `test_two_agents_same_topic_returns_pause` — Conservador e Investimentos pedem "investment horizon"; `kind="pause"`; `pause_question.requesting_agents == (conservative, investments)`.
     - `test_three_agents_same_topic_returns_pause_with_three_requesters`.
     - `test_normalization_handles_variations` — Conservador: `"What is your investment horizon?"`, Investimentos: `"investment horizon for the user"` → mesma chave (top-3 tokens significativos: `horizon investment`).
     - `test_normalization_strips_punctuation` — `"horizon!?"` e `"horizon"` agrupam.
     - `test_normalization_lowercase` — `"HORIZON"` e `"horizon"`.
     - `test_normalization_strips_stopwords` — `"the horizon of the investment"` e `"horizon investment"` mesma chave.
     - `test_two_topics_both_with_two_agents_picks_one_deterministic`:
       - Tópico A (`horizon investment`): 2 agentes.
       - Tópico B (`income monthly stable`): 2 agentes.
       - Tie-break: alfabética (`horizon` < `income`); `pause_question.topic` começa com `horizon`.
     - `test_pause_takes_priority_over_solo_requests` — 1 tópico com 2 agentes + outro com 1; `kind="pause"`; `solo_requests=()` (descartado).
     - `test_original_phrasings_preserved_in_order` — agentes em ordem fixa Conservador → QoL → Investimentos; `original_phrasings` segue ordem alfabética dos agentes.
     - `test_message_with_empty_missing_info_ignored` — agente com `missing_info=()` não bloqueia agrupamento.

2. Criar `tests/integration/debate/test_debate_service_pause_resume.py`:
   - Fixtures: `integration_db_session`, helper `make_debate_with_r1(messages)` que cria debate via `DebateSessionRepository.create_with_snapshot` e popula `r1_messages` direto.
   - Testes de `aggregate_after_round_1`:
     - `test_aggregate_after_round_1_pauses_when_two_agents_match`:
       - r1 com 2 agentes pedindo "investment horizon", 1 com `missing_info=()`.
       - Run; recarrega debate; assert `status == paused_awaiting_user` e `pending_question` é dict com chaves esperadas.
     - `test_aggregate_after_round_1_does_not_pause_with_solo_request` — `status` permanece `running`; `pending_question is None`.
     - `test_aggregate_after_round_1_persists_pending_question` — round-trip via `repository.load`.
     - `test_aggregate_after_round_1_sets_conversation_state_to_awaiting_debate_answer`:
       - Setup: `conversation_session` em `idle`.
       - Run.
       - Assert `conv.state == awaiting_debate_answer`, `state_payload["debate_id"] == debate.id`.
     - `test_aggregate_after_round_1_abandons_other_paused_debates_for_same_user`:
       - Setup: cria 2 debates `paused_awaiting_user` para o mesmo `telegram_user_id` (manualmente).
       - Run aggregate em um terceiro debate (também desse user).
       - Assert os 2 anteriores ficaram `abandoned`; o novo é `paused_awaiting_user`.
     - `test_aggregate_after_round_1_raises_when_r1_missing`.
   - Testes de `resume_with_user_answer`:
     - `test_resume_with_user_answer_injects_into_user_context`:
       - Setup: debate `paused_awaiting_user` com `pending_question`.
       - Run `resume_with_user_answer(debate_id, "5 years")`.
       - Recarrega; assert `snapshot.user_supplied_context.entries` tem 1 entry; `entries[0][1] == "5 years"`.
     - `test_resume_with_user_answer_resets_status_to_running`.
     - `test_resume_with_user_answer_clears_pending_question`.
     - `test_resume_with_user_answer_resets_conversation_to_idle`.
     - `test_resume_with_user_answer_raises_when_not_paused`.
     - `test_resume_with_user_answer_raises_when_no_pending_question`.
     - `test_resume_with_user_answer_preserves_original_snapshot_fields` — `decision_request`, `cashflow_projection`, etc., inalterados.

3. Rodar `.venv/bin/pytest tests/unit/debate/test_missing_info_aggregator.py tests/integration/debate/test_debate_service_pause_resume.py -v` → **vermelho**.

**Pausa para aprovação.**

---

### Grupo 2 — MissingInfoAggregator (one agent, sequencial após 1)

**Tarefa:** Implementar aggregator puro.

1. Criar `polaris/debate/domain/services/missing_info_aggregator.py`:
   - Imports: `from dataclasses import dataclass`; `from typing import Literal`; `from polaris.debate.domain.agent_message import AgentMessage, AgentName`.
   - Constants:
     ```python
     _STOPWORDS = frozenset({
         "the", "a", "an", "is", "are", "was", "were",
         "of", "for", "in", "on", "with", "to", "and", "or",
         "your", "my", "this", "that", "what", "how", "do", "does",
     })
     _TOPIC_KEY_TOKENS = 3
     ```
   - Helpers:
     ```python
     def _normalize(text: str) -> tuple[str, ...]:
         clean = "".join(c.lower() if c.isalnum() or c.isspace() else " " for c in text)
         tokens = [t for t in clean.split() if t and t not in _STOPWORDS]
         return tuple(sorted(tokens))

     def _topic_key(tokens: tuple[str, ...]) -> str:
         return " ".join(tokens[:_TOPIC_KEY_TOKENS])
     ```
   - Dataclasses:
     ```python
     @dataclass(frozen=True)
     class AggregatedQuestion:
         topic: str
         requesting_agents: tuple[AgentName, ...]
         original_phrasings: tuple[str, ...]

     @dataclass(frozen=True)
     class MissingInfoOutcome:
         kind: Literal["pause", "continue_with_caveat", "no_missing_info"]
         pause_question: AggregatedQuestion | None = None
         solo_requests: tuple[AggregatedQuestion, ...] = ()
     ```
   - `class MissingInfoAggregator`:
     ```python
     def aggregate(
         self, messages: tuple[AgentMessage, ...]
     ) -> MissingInfoOutcome:
         # Collect (agent, info_text) pairs, preserving fixed agent order
         ordered_agents = (
             AgentName.conservative,
             AgentName.quality_of_life,
             AgentName.investments,
         )
         by_agent = {m.agent: m for m in messages}
         collected: list[tuple[AgentName, str, str]] = []  # (agent, topic_key, original)
         for a in ordered_agents:
             msg = by_agent.get(a)
             if msg is None:
                 continue
             for info in msg.missing_info:
                 tokens = _normalize(info)
                 if not tokens:
                     continue
                 collected.append((a, _topic_key(tokens), info))

         if not collected:
             return MissingInfoOutcome(kind="no_missing_info")

         # Group by topic_key
         groups: dict[str, list[tuple[AgentName, str]]] = {}
         for agent, key, original in collected:
             groups.setdefault(key, []).append((agent, original))

         # Find pause candidates (>=2 distinct agents)
         pause_candidates = [
             (key, items) for key, items in groups.items()
             if len({a for a, _ in items}) >= 2
         ]
         if pause_candidates:
             # Tie-break: most agents, then alphabetical key
             pause_candidates.sort(
                 key=lambda kv: (-len({a for a, _ in kv[1]}), kv[0])
             )
             best_key, best_items = pause_candidates[0]
             agents = tuple(sorted({a for a, _ in best_items}, key=lambda x: x.value))
             phrasings = tuple(o for _, o in best_items)
             return MissingInfoOutcome(
                 kind="pause",
                 pause_question=AggregatedQuestion(
                     topic=best_key,
                     requesting_agents=agents,
                     original_phrasings=phrasings,
                 ),
             )

         # All groups have exactly 1 agent — solo requests
         solos = []
         for key, items in sorted(groups.items()):
             agents = tuple({a for a, _ in items})
             phrasings = tuple(o for _, o in items)
             solos.append(
                 AggregatedQuestion(
                     topic=key,
                     requesting_agents=agents,
                     original_phrasings=phrasings,
                 )
             )
         return MissingInfoOutcome(
             kind="continue_with_caveat",
             solo_requests=tuple(solos),
         )
     ```

2. Rodar `.venv/bin/pytest tests/unit/debate/test_missing_info_aggregator.py -v` → **verde**.

**Convenções obrigatórias:**

- Domain service: pure Python, zero ORM, zero `Session`.
- Sem dependência de Pydantic (domínio dataclass).

---

### Grupo 3 — DebateService + repository helper + re-exports (one agent, sequencial após 2)

**Tarefa:** Wire na application service e expor.

1. Modificar `polaris/debate/repository.py`:
   - Adicionar:
     ```python
     def abandon_other_paused_for_user(
         self, *, telegram_user_id: int, except_debate_id: str
     ) -> int:
         from sqlalchemy import update
         stmt = (
             update(DebateSessionModel)
             .where(
                 DebateSessionModel.telegram_user_id == telegram_user_id,
                 DebateSessionModel.status == DebateStatus.paused_awaiting_user,
                 DebateSessionModel.id != except_debate_id,
             )
             .values(
                 status=DebateStatus.abandoned,
                 updated_at=datetime.now(UTC),
             )
         )
         result = self._session.execute(stmt)
         self._session.flush()
         return result.rowcount or 0
     ```

2. Modificar `polaris/debate/service.py`:
   - Imports: `MissingInfoAggregator`, `MissingInfoOutcome` de `domain.services.missing_info_aggregator`; `ConversationSessionService`; `DebateStatus`, `ConversationState` de `polaris.db.enums`; `datetime, UTC`.
   - Adicionar em `DebateService`:
     ```python
     def aggregate_after_round_1(
         self,
         *,
         debate_id: str,
         conversation_service: ConversationSessionService,
     ) -> MissingInfoOutcome:
         debate = self._repo.load(debate_id)
         if debate is None:
             raise ValueError(f"debate {debate_id} not found")
         if not debate.r1_messages:
             raise ValueError(f"debate {debate_id} has no R1 messages")
         r1 = tuple(AgentMessageMapper.from_json(d) for d in debate.r1_messages)
         outcome = MissingInfoAggregator().aggregate(r1)

         if outcome.kind == "pause":
             question = outcome.pause_question
             debate.status = DebateStatus.paused_awaiting_user
             debate.pending_question = {
                 "topic": question.topic,
                 "requesting_agents": [a.value for a in question.requesting_agents],
                 "original_phrasings": list(question.original_phrasings),
                 "round": 1,
             }
             self._repo.abandon_other_paused_for_user(
                 telegram_user_id=debate.telegram_user_id,
                 except_debate_id=debate.id,
             )
             self._repo.save(debate)
             now = datetime.now(UTC)
             conversation_service.set_state(
                 debate.telegram_user_id,
                 state=ConversationState.awaiting_debate_answer,
                 payload={"debate_id": debate.id},
                 now=now,
             )
         return outcome

     def resume_with_user_answer(
         self,
         *,
         debate_id: str,
         answer: str,
         conversation_service: ConversationSessionService,
     ) -> None:
         debate = self._repo.load(debate_id)
         if debate is None:
             raise ValueError(f"debate {debate_id} not found")
         if debate.status != DebateStatus.paused_awaiting_user:
             raise ValueError(
                 f"debate {debate_id} is not paused (status={debate.status.value})"
             )
         if debate.pending_question is None:
             raise ValueError(f"debate {debate_id} has no pending question")
         phrasings = debate.pending_question.get("original_phrasings", [])
         question_text = "; ".join(phrasings) if phrasings else "<unknown>"
         debate.snapshot = debate.snapshot.with_user_context(question_text, answer)
         debate.status = DebateStatus.running
         debate.pending_question = None
         self._repo.save(debate)
         now = datetime.now(UTC)
         conversation_service.reset_to_idle(debate.telegram_user_id, now=now)
     ```

3. Modificar `polaris/debate/__init__.py`:
   - Re-exportar `MissingInfoAggregator`, `MissingInfoOutcome`, `AggregatedQuestion`.

4. Rodar `.venv/bin/pytest tests/unit/debate tests/integration/debate -v` → **verde**.
5. Rodar `.venv/bin/pytest -q` (suite completa).
6. Rodar `.venv/bin/ruff check polaris tests` + `ruff format`.

**Convenções obrigatórias:**

- Application service não chama `session.commit()`.
- `pending_question` é `dict[str, Any]` JSON-serializável (lista de strings, não `AgentName` enum).
- `with_user_context` preserva imutabilidade do snapshot original.

---

## Condição de Conclusão

- Todos os critérios em `spec.md` satisfeitos.
- `.venv/bin/pytest tests/unit/debate tests/integration/debate -v` passa.
- `.venv/bin/pytest -q` passa.
- `.venv/bin/ruff check polaris tests migrations` passa.
- Atualizar `.specs/state.md`: feature 61 → `concluida`.
