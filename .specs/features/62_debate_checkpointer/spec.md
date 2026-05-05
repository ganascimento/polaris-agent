# Feature 62 — debate_checkpointer

## Objetivo

Wrap the full debate flow (R1 → aggregate need_info → R2 → R3 → judge → formatter) into a **LangGraph state graph** persisted via the official `langgraph.checkpoint.sqlite.SqliteSaver` ([PRD §6.4.5](../../prd.md#645-pergunta-ao-usuário-entre-rodadas), [§7.2](../../prd.md#72-stack-técnica)). The checkpointer guarantees that **graph execution state** (which node ran, intermediate values) survives a container restart, complementing the **domain state** already persisted to `debate_session` by feature 61.

The graph defines explicit nodes (`r1`, `aggregate_after_r1`, `r2`, `r3`, `judge`, `format`) and uses a LangGraph `interrupt` at the `aggregate_after_r1` node when `MissingInfoOutcome.kind == "pause"` — the exact same pause/resume mechanic as feature 61, but now driven by LangGraph rather than ad-hoc service calls. Resume is still a single entry point: a user answer arrives → orchestrator looks up the in-progress graph by `debate_id` (used as `thread_id`), injects the answer into snapshot via existing `DebateService.resume_with_user_answer`, and invokes the graph again — LangGraph fast-forwards from the checkpointed `aggregate_after_r1` node.

This feature **destrava** features 65 (timeouts wrap the graph invocation) and 38 (`evaluate_purchase` tool dispatches the graph). Features 63 (judge) and 64 (formatter) provide the node implementations consumed by `judge` and `format` nodes — they are independent of LangGraph and can be developed in parallel.

---

## Referência nos Specs

- prd.md: §6.4.2 (746–766 — round semantics), §6.4.5 (785–798 — pause/resume), §6.4.6 (799–809 — degenerate cases), §6.4.7 (810–851 — full flow), §7.2 (915–939 — LangGraph in stack)
- schema.md: nada novo. `debate_session` já persiste o estado de domínio (snapshot, r1/r2/r3, pending_question, status). LangGraph SqliteSaver cria suas próprias tabelas (`checkpoints`, `writes`) no mesmo arquivo SQLite via instância separada.
- tools.md: nenhuma — interna do orquestrador. Tool `evaluate_purchase` (feature 38) consumirá `DebateService.run_decision_graph(...)`.
- use_cases.md: §6 ("Pausa do debate em need_info agregado por ≥ 2 agentes; pergunta no chat", "Retomada do debate horas depois (LangGraph checkpointer + SQLite)").

---

## Arquivos Envolvidos

**Criar:**

- `polaris/debate/graph/__init__.py` — re-exports.
- `polaris/debate/graph/state.py`:
  - `class DebateGraphState(TypedDict)`:
    - `debate_id: str`
    - `telegram_user_id: int`
    - `snapshot: dict[str, Any]` (serialized; reidratado via `SnapshotMapper.from_json` no início de cada nó que precisa do `Snapshot` domínio)
    - `r1_messages: list[dict[str, Any]]` (serialized AgentMessage)
    - `r2_messages: list[dict[str, Any]]`
    - `r3_messages: list[dict[str, Any]]`
    - `pending_question: dict[str, Any] | None`
    - `verdict: dict[str, Any] | None` — populado pelo nó `judge` (feature 63)
    - `formatted_response: str | None` — populado pelo nó `format` (feature 64)
    - `status: str` — `running | paused_awaiting_user | completed | abandoned`
- `polaris/debate/graph/checkpointer.py`:
  - `def get_checkpointer(db_path: str | None = None) -> BaseCheckpointSaver` — retorna `SqliteSaver` apontando para `db_path` (default: o path do SQLite da app, lido via `get_settings().database_url` ou helper compartilhado). Cache em módulo (singleton) para que a connection seja compartilhada entre invocações no mesmo processo.
  - Não usa `polaris.db.get_engine()` direto — `SqliteSaver` espera uma `sqlite3.Connection`, não o engine SQLAlchemy. Conexão é obtida via `sqlite3.connect(db_path, check_same_thread=False)`.
- `polaris/debate/graph/builder.py`:
  - `def build_debate_graph(*, agents: tuple[BaseAgent, ...], session_factory: Callable[[], Session]) -> CompiledStateGraph`:
    - Constrói `StateGraph(DebateGraphState)`.
    - Nós (em ordem): `r1`, `aggregate_after_r1`, `r2`, `r3`, `judge`, `format`.
    - Cada nó é uma função `(state) -> partial_state` que abre uma `Session` via `session_factory`, executa o `DebateService` correspondente, retorna a atualização de estado, e fecha a session (commit dentro do nó porque LangGraph orquestra o nó como unidade atômica).
    - Edges:
      - `START → r1`.
      - `r1 → aggregate_after_r1`.
      - `aggregate_after_r1 → conditional`:
        - Se `state["status"] == "paused_awaiting_user"` → `interrupt("waiting_user_answer")` e termina a invocação atual.
        - Senão → `r2`.
      - `r2 → conditional`:
        - Se r2 produziu mensagens compatíveis sem refute pendente → `judge` (skip R3 conforme §6.4.4).
        - Senão (should_run_r3 true) → `r3`.
      - `r3 → judge`.
      - `judge → format`.
      - `format → END`.
    - Compila com `checkpointer=get_checkpointer()`.
- `polaris/debate/graph/nodes.py` — funções dos nós (helpers internos).
- `polaris/debate/service.py` (modificar): adicionar:
  - `DebateService.run_decision_graph(self, *, debate_id: str, agents: tuple[BaseAgent, ...]) -> DebateGraphState` — lança o grafo via `graph.invoke({"debate_id": debate_id, ...inicial state}, config={"configurable": {"thread_id": debate_id}})`. Se já existe checkpoint pra esse `thread_id`, LangGraph retoma; caso contrário, começa do `START`.
  - Reusa internamente `DebateService.run_round_1`, `aggregate_after_round_1`, `run_round_2`, `run_round_3`, `resume_with_user_answer` (estes já existem; o grafo é uma orquestração).
- `tests/integration/debate/test_debate_graph.py` — cobertura conforme critérios.
- `tests/integration/debate/test_debate_graph_resume.py` — cobertura específica de retomada.

**Modificar:**

- `polaris/debate/__init__.py` — re-exportar `build_debate_graph`, `DebateGraphState`, `get_checkpointer`.
- `polaris/config/settings.py` (eventualmente para feature 65): adicionar config de path de checkpointer (mesma DB do app, derivado).

---

## Critérios de Aceitação

**Graph build:**

- [ ] `build_debate_graph(...)` retorna `CompiledStateGraph` com nós `r1`, `aggregate_after_r1`, `r2`, `r3`, `judge`, `format` (todos presentes em `graph.get_graph().nodes`).
- [ ] Edge condicional após `aggregate_after_r1` diferencia entre "pausar" e "seguir para R2".
- [ ] Edge condicional após `r2` decide entre `r3` (gatilho duplo) e `judge` (skip R3).

**Checkpointer:**

- [ ] `get_checkpointer(db_path=tmp.db)` retorna `SqliteSaver` instanciado com conexão a `tmp.db`.
- [ ] Mesma instância retornada em chamadas subsequentes com o mesmo `db_path` (singleton).
- [ ] Path default usa o database URL da app (via `Settings`); explicitamente compartilhado com o engine SQLAlchemy para que ambos vejam o mesmo arquivo, **mas conexões separadas** — `sqlite3.Connection(check_same_thread=False)` para LangGraph.

**Caminho feliz (sem pausa):**

- [ ] Setup: r1 sem `missing_info`, agentes fakes determinísticos retornam mensagens válidas para R1, R2; juiz mockado retorna verdict; formatter mockado retorna string.
- [ ] `DebateService.run_decision_graph(debate_id, agents)` retorna `DebateGraphState` com `status == "completed"` e `formatted_response` populado.
- [ ] `debate.r1_messages`, `debate.r2_messages` populados na DB; `debate.status == DebateStatus.completed`.
- [ ] LangGraph criou checkpoints na tabela própria (verificável via query no SQLite).

**Skip R3 (todos compatíveis após R2):**

- [ ] R2 sem mudança de stance → graph pula direto para `judge` (verificável: nó `r3` não foi executado, `state["r3_messages"] == []`).

**Trigger R3:**

- [ ] R2 com mudança de stance + refute → nó `r3` é executado e `r3_messages` populado.

**Pausa por need_info (interrupt):**

- [ ] R1 com 2 agentes pedindo o mesmo `missing_info` → graph pausa após `aggregate_after_r1`; `state["status"] == "paused_awaiting_user"`.
- [ ] `state["pending_question"]` é dict válido (mesmo schema da feature 61).
- [ ] Nó `r2` **não foi executado** (verificável via fakes).
- [ ] `debate_session.status == paused_awaiting_user` na DB; `conversation_session.state == awaiting_debate_answer`.

**Retomada após interrupt:**

- [ ] Após pausa, chamar `DebateService.resume_with_user_answer(debate_id, "5 years", conv_svc)` injeta a resposta no snapshot.
- [ ] Re-invocar `run_decision_graph(debate_id, agents)` retoma do checkpoint — nó `r1` **não roda de novo** (snapshot.r1 preservado); graph segue para `r2 → r3? → judge → format`.
- [ ] Estado final tem `r1_messages` original (não duplicado) + r2 + verdict + formatted_response.

**Retomada após restart simulado (cold-start):**

- [ ] Após pausa, criar **nova instância** do grafo e do checkpointer (simulando processo reiniciado), apontando para o mesmo arquivo SQLite.
- [ ] Resumir conforme acima — graph encontra checkpoint pelo `thread_id` (debate_id) e continua.
- [ ] Resultado idêntico ao caso de retomada in-process.

**Casos degenerados:**

- [ ] Graph com Round1Result vazio (todos os 3 agentes falharam em R1) → nó `aggregate_after_r1` marca `state["status"] = "completed"` (ou "abandoned") com caveat agregado e pula para `judge`. Decisão de implementação: **prossegue para o juiz** com r1 vazio; juiz gera "no recommendation possible — all agents failed" (consistência com §6.4.6).
- [ ] Graph não retenta nós em caso de exceção — propaga; caller (orquestrador externo, futura feature 65) decide.

**Persistência DB:**

- [ ] Cada nó que persiste em `debate_session` (r1, aggregate, r2, r3, judge) abre uma `Session` independente via `session_factory`, persiste, commita, fecha. Nós são unidades atômicas.
- [ ] LangGraph checkpointer tables (`checkpoints`, `writes`) coexistem no mesmo `polaris.db` arquivo sem colidir com tabelas de domínio.

**Testes (LLM/agentes mockados):**

- [ ] `test_graph_happy_path_no_pause`.
- [ ] `test_graph_skips_r3_when_no_stance_change`.
- [ ] `test_graph_runs_r3_when_triggered`.
- [ ] `test_graph_pauses_at_aggregate_when_need_info_2_plus_agents`.
- [ ] `test_graph_does_not_run_r2_when_paused` — fake R2 nunca chamado.
- [ ] `test_graph_resumes_after_user_answer_in_process`.
- [ ] `test_graph_resumes_after_simulated_restart` — nova instância de grafo + checkpointer.
- [ ] `test_graph_persists_to_debate_session_after_each_node`.
- [ ] `test_graph_thread_id_is_debate_id` — checkpoint key matches debate_id.
- [ ] `test_get_checkpointer_returns_singleton_for_same_path`.
- [ ] `test_graph_completes_with_failed_agents_in_r1` — R1 vazia → graph segue para judge com state apropriado.
- [ ] LLM **nunca** chamado de verdade — agentes via `FakeAgent`; juiz e formatter mockados quando necessário (judge é puro Python na feature 63, formatter usa wrapper LLM mockado).

---

## Fora do Escopo

- R1 paralela / R2 sequencial / R3 condicional / aggregate_after_round_1 / resume_with_user_answer — já entregues nas features 58–61. Esta feature **reusa** os métodos da `DebateService`.
- Juiz determinístico (implementação do nó `judge`) — feature 63. Aqui apenas o **slot** no grafo; o teste mockará a função do nó.
- Formatter LLM (implementação do nó `format`) — feature 64.
- Deadline global de 150s + per-call timeouts — feature 65 (envolverá `graph.invoke` em `asyncio.wait_for` ou similar).
- Tool `evaluate_purchase` que dispara o grafo via tool call — feature 38.
- Cleanup de checkpoints expirados — fora do MVP. Checkpoints do LangGraph crescem indefinidamente; trade-off aceitável dado o volume single-user (~1 debate/dia).
- Concurrent debates per user — invariante do schema diz no máximo 1 paused por user; se houver 2 debates, o anterior vira `abandoned` (já implementado em feature 61).
- Checkpointer com Postgres — single-user, single-machine; SQLite é suficiente.
