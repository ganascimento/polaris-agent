# Tasks — Feature 62: debate_checkpointer

## Antes de Começar

Ler antes de escrever qualquer código:

- `CLAUDE.md` — convenções gerais; especificamente "Camadas — controller / service / domain / repository" e "Notas práticas DDD" (transação por nó do grafo é o entrypoint efetivo).
- `.specs/features/62_debate_checkpointer/spec.md` — contrato e critérios.
- `.specs/features/58_debate_round_1/spec.md` até `61_need_info_aggregation/spec.md` — para entender métodos da `DebateService` que esta feature compõe no grafo.
- `.specs/prd.md` §6.4.5 (785–798), §6.4.7 (810–851 — diagrama do fluxo completo), §7.2 (915–939 — LangGraph na stack).
- LangGraph docs: `langgraph.checkpoint.sqlite.SqliteSaver`, `langgraph.graph.StateGraph`, `interrupt`, conditional edges. Não ler PRD além das seções acima.
- `polaris/debate/service.py` — `DebateService` existente, métodos `run_round_1/2/3`, `aggregate_after_round_1`, `resume_with_user_answer`.
- `polaris/debate/repository.py` — `DebateSessionRepository`.
- `polaris/debate/mapper.py` — `SnapshotMapper.to_json/from_json`, `AgentMessageMapper.to_json/from_json`.
- `polaris/conversation/service.py` — `ConversationSessionService` (consumido em `aggregate_after_r1` e `resume`).
- `polaris/db/engine.py` — onde está `get_engine()` e como o path do SQLite é configurado.
- `polaris/config/settings.py` — para localizar o `database_url` ou equivalente.
- `tests/integration/debate/_fake_agent.py` — reusar.
- `.specs/notes.md` seção "Padrões reutilizáveis" — `owns_session` e session-per-entrypoint patterns.

---

## Plano de Execução

3 grupos. **TDD aplica** — graph é unidade testável com fakes.

- **Grupo 1 (sequencial):** testes do grafo (caminho feliz, pausa, retomada, retomada após restart). **Pausa para aprovação.**
- **Grupo 2 (sequencial após 1):** state TypedDict + checkpointer singleton + builder + nodes.
- **Grupo 3 (sequencial após 2):** `DebateService.run_decision_graph` + re-exports.

**Dependências:** features 58, 59, 60, 61 todas `concluida`. **Note:** features 63 (judge) e 64 (formatter) ainda **não** existem quando esta feature for desenvolvida; os nós `judge` e `format` neste grafo são **stubs intercambiáveis** — recebem callable injetado via parâmetro de `build_debate_graph(*, judge_fn, formatter_fn)`. Em testes, são mockados; em produção, features 63/64 fornecerão as implementações concretas.

---

### Grupo 1 — Testes (one agent)

**Tarefa:** Escrever testes antes da implementação.

1. Criar `tests/integration/debate/test_debate_graph.py`:
   - Helpers: `_judge_stub_returns(verdict_dict)` e `_formatter_stub_returns(text)` para injetar nas factories.
   - Testes:
     - `test_graph_happy_path_no_pause`: r1 sem missing_info, r2 com responds_to ok, no stance change → judge stub returns verdict, formatter stub returns "OK". Verificar `state["status"] == "completed"` e `formatted_response == "OK"`.
     - `test_graph_skips_r3_when_no_stance_change`: r3 fake count == 0.
     - `test_graph_runs_r3_when_triggered`: r3 fake count == 3; gatilho duplo configurado via stances dos r1/r2.
     - `test_graph_pauses_at_aggregate_when_need_info_2_plus_agents`: r1 com 2 agentes pedindo "investment horizon" → after invoke, `state["status"] == "paused_awaiting_user"`; `pending_question` populated.
     - `test_graph_does_not_run_r2_when_paused`: assert que fake R2 agents `calls == []`.
     - `test_graph_persists_to_debate_session_after_each_node`: load via repo após cada chamada; r1, aggregate, etc. visíveis.
     - `test_graph_thread_id_is_debate_id`: cria 2 debates distintos, ambos com r1 stubs distintos; cada um produz seu próprio checkpoint sem cross-contamination.
     - `test_get_checkpointer_returns_singleton_for_same_path`: 2 chamadas com mesmo path retornam mesmo objeto.
     - `test_graph_completes_with_failed_agents_in_r1`: 3 agentes raise em r1 → judge stub é chamado com r1 vazio; verdict gerado.

2. Criar `tests/integration/debate/test_debate_graph_resume.py`:
   - `test_graph_resumes_after_user_answer_in_process`:
     - Setup: cria debate, dispara graph, pausa.
     - Resume: `service.resume_with_user_answer(debate_id, "5 years", conv_svc)`.
     - Re-invoke `run_decision_graph(debate_id, agents)`.
     - Assert: r1 fake `calls == 1` (não rerun); r2/r3/judge/format executados; `formatted_response` populado.
   - `test_graph_resumes_after_simulated_restart`:
     - Após pausa, **descartar** instâncias de `graph` e `checkpointer` (chamar `_clear_singleton_for_test()` ou abrir nova conexão sqlite).
     - Construir nova instância de grafo (apontando para mesmo db_path).
     - Re-invoke.
     - Assert resultado idêntico ao caso in-process.

3. Convenções: LLM **nunca** chamado; agentes são `FakeAgent`; `judge_fn` e `formatter_fn` são stubs Python passados ao builder.

4. Rodar `.venv/bin/pytest tests/integration/debate/test_debate_graph.py tests/integration/debate/test_debate_graph_resume.py -v` → **vermelho**.

**Pausa para aprovação.**

---

### Grupo 2 — State + Checkpointer + Builder + Nodes (one agent, sequencial após 1)

**Tarefa:** Implementar a infra do grafo.

1. Criar `polaris/debate/graph/__init__.py` (vazio inicialmente; populado no Grupo 3).

2. Criar `polaris/debate/graph/state.py`:
   ```python
   from typing import Any, TypedDict

   class DebateGraphState(TypedDict, total=False):
       debate_id: str
       telegram_user_id: int
       snapshot: dict[str, Any]
       r1_messages: list[dict[str, Any]]
       r2_messages: list[dict[str, Any]]
       r3_messages: list[dict[str, Any]]
       pending_question: dict[str, Any] | None
       verdict: dict[str, Any] | None
       formatted_response: str | None
       status: str
   ```

3. Criar `polaris/debate/graph/checkpointer.py`:
   - `_singleton: dict[str, BaseCheckpointSaver] = {}`.
   - `def get_checkpointer(db_path: str | None = None) -> BaseCheckpointSaver`:
     - `path = db_path or _resolve_default_db_path()` (helper que lê settings ou cai pra `polaris.db`).
     - Se `path in _singleton`: retorna cached.
     - Senão: `conn = sqlite3.connect(path, check_same_thread=False)`; `saver = SqliteSaver(conn)`; cache + retorna.
   - `def _clear_singleton_for_test() -> None`: limpa cache; usado nos testes de "simulated restart".

4. Criar `polaris/debate/graph/nodes.py`:
   - `def make_r1_node(*, agents: tuple[BaseAgent, ...], session_factory) -> Callable[[DebateGraphState], dict]`:
     - Função interna recebe `state`; abre session; instancia `DebateService(session)`; chama `run_round_1(debate_id=state["debate_id"], agents=agents)`; commita; retorna `{"r1_messages": [AgentMessageMapper.to_json(m) for m in result.messages]}`.
   - `make_aggregate_after_r1_node`: chama `service.aggregate_after_round_1(...)`. Se outcome.kind == "pause": retorna `{"status": "paused_awaiting_user", "pending_question": <dict>}`. Senão: `{"status": "running"}`.
   - `make_r2_node`, `make_r3_node`: análogos.
   - `make_judge_node(judge_fn)`: chama `judge_fn(r1_messages, r2_messages, r3_messages, snapshot) -> verdict_dict`; retorna `{"verdict": ...}`.
   - `make_format_node(formatter_fn)`: chama `formatter_fn(verdict, locale) -> str`; retorna `{"formatted_response": ..., "status": "completed"}`.
   - Decisão: **`judge_fn` e `formatter_fn` recebidos como parâmetros** do builder — features 63 e 64 fornecerão; esta feature usa stubs em testes.

5. Criar `polaris/debate/graph/builder.py`:
   ```python
   from langgraph.graph import StateGraph, END

   def build_debate_graph(
       *,
       agents: tuple[BaseAgent, ...],
       session_factory: Callable[[], Session],
       judge_fn,
       formatter_fn,
       checkpointer: BaseCheckpointSaver | None = None,
   ) -> CompiledStateGraph:
       graph = StateGraph(DebateGraphState)
       graph.add_node("r1", make_r1_node(agents=agents, session_factory=session_factory))
       graph.add_node(
           "aggregate_after_r1",
           make_aggregate_after_r1_node(session_factory=session_factory),
       )
       graph.add_node("r2", make_r2_node(agents=agents, session_factory=session_factory))
       graph.add_node("r3", make_r3_node(agents=agents, session_factory=session_factory))
       graph.add_node("judge", make_judge_node(judge_fn))
       graph.add_node("format", make_format_node(formatter_fn))

       graph.set_entry_point("r1")
       graph.add_edge("r1", "aggregate_after_r1")
       graph.add_conditional_edges(
           "aggregate_after_r1",
           _route_after_aggregate,  # returns "pause" or "continue"
           {"pause": END, "continue": "r2"},
       )
       graph.add_conditional_edges(
           "r2",
           _route_after_r2,  # returns "r3" or "judge"
           {"r3": "r3", "judge": "judge"},
       )
       graph.add_edge("r3", "judge")
       graph.add_edge("judge", "format")
       graph.add_edge("format", END)

       return graph.compile(checkpointer=checkpointer or get_checkpointer())
   ```
   - `_route_after_aggregate(state) -> "pause" | "continue"`: olha `state["status"]`.
   - `_route_after_r2(state) -> "r3" | "judge"`: reusa `detect_stance_change_with_refute(r1, r2)` da feature 60.

6. Rodar testes → **verde** (mas só os que não dependem de `run_decision_graph` ainda; eles ficam vermelhos até Grupo 3).

**Convenções obrigatórias:**

- Sem retry interno; cada nó é unidade atômica.
- Cada nó abre/fecha session própria via `session_factory` — graph é "controller" pra DDD.
- `judge_fn` / `formatter_fn` são parâmetros — features futuras injetam; teste injeta stubs.

---

### Grupo 3 — DebateService.run_decision_graph + re-exports (one agent, sequencial após 2)

**Tarefa:** Wire na application service e expor.

1. Modificar `polaris/debate/service.py`:
   - `DebateService.run_decision_graph(self, *, debate_id, agents, judge_fn, formatter_fn) -> DebateGraphState`:
     - Carrega debate via repo (raise se não existe).
     - Cria `session_factory = lambda: get_session()` (lazy import como em padrão `owns_session`).
     - `graph = build_debate_graph(agents=agents, session_factory=session_factory, judge_fn=judge_fn, formatter_fn=formatter_fn)`.
     - Initial state pode ser parcial (LangGraph mescla com checkpoint existente):
       ```python
       initial = {
           "debate_id": debate.id,
           "telegram_user_id": debate.telegram_user_id,
           "snapshot": SnapshotMapper.to_json(debate.snapshot),
           "r1_messages": debate.r1_messages or [],
           "r2_messages": debate.r2_messages or [],
           "r3_messages": debate.r3_messages or [],
           "pending_question": debate.pending_question,
           "status": debate.status.value,
       }
       ```
     - `final_state = graph.invoke(initial, config={"configurable": {"thread_id": debate.id}})`.
     - Retorna `final_state`.

2. Modificar `polaris/debate/__init__.py`:
   - Re-exportar `build_debate_graph`, `DebateGraphState`, `get_checkpointer`.

3. Rodar `.venv/bin/pytest tests/integration/debate/test_debate_graph.py tests/integration/debate/test_debate_graph_resume.py -v` → **verde**.
4. Rodar `.venv/bin/pytest -q` (suite completa) — sem regressão.
5. Rodar `.venv/bin/ruff check polaris tests` + `ruff format`.

---

## Condição de Conclusão

- Todos os critérios em `spec.md` satisfeitos.
- `.venv/bin/pytest tests/integration/debate -v` passa.
- `.venv/bin/pytest -q` (suite completa) passa.
- `.venv/bin/ruff check polaris tests migrations` passa.
- Atualizar `.specs/state.md`: feature 62 → `concluida`.
