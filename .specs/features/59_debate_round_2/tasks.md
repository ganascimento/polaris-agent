# Tasks — Feature 59: debate_round_2

## Antes de Começar

Ler antes de escrever qualquer código:

- `CLAUDE.md` — convenções gerais; especificamente "Camadas — controller / service / domain / repository" e "Notas práticas DDD".
- `.specs/features/59_debate_round_2/spec.md` — contrato e critérios.
- `.specs/features/58_debate_round_1/spec.md` e `tasks.md` — pattern do `Round1Runner` que esta feature replica com diferenças (sequencial, validação de `responds_to`, cálculo de `should_run_r3`).
- `.specs/prd.md` §6.4.1 (705–745), §6.4.2 (746–766 — "Por que sequencial: refutação só faz sentido tendo lido o outro"), §6.4.3 (767–776 — visibilidade R2), §6.4.4 (777–784 — critério de parada), §6.4.6 (799–809).
- `polaris/debate/agents/_base.py` — `BaseAgent.decide`, `AgentVisibility`. **Não modificar.**
- `polaris/debate/domain/agent_message.py` — `AgentMessage`, `RespondsToRef`, `ResponseType.refute`.
- `polaris/debate/domain/services/round_1.py` — referência de estilo do runner (criado pela feature 58).
- `polaris/debate/repository.py`, `mapper.py` — pattern de persistência.
- `tests/integration/debate/_fake_agent.py` (criado pela feature 58) — reusar `FakeAgent`.
- `.specs/notes.md` seção "Padrões reutilizáveis".

---

## Plano de Execução

3 grupos. **TDD aplica**.

- **Grupo 1 (sequencial):** testes de `Round2Runner` + `DebateService.run_round_2`. **Pausa para aprovação.**
- **Grupo 2 (sequencial após 1):** `Round2Runner` em `polaris/debate/domain/services/round_2.py`.
- **Grupo 3 (sequencial após 2):** `DebateService.run_round_2` + re-exports.

**Dependências:** features 53–58 todas `concluida`. `Round1Runner`, `FakeAgent`, `DebateService.__init__` precisam existir.

---

### Grupo 1 — Testes (one agent)

**Tarefa:** Escrever testes antes da implementação.

1. Reusar `FakeAgent` da feature 58. Helper local `_make_msg(agent, round, stance, responds_to=...)` em `_factories.py` ou inline.

2. Criar `tests/integration/debate/test_round_2.py`:
   - `test_runs_in_fixed_order` — fakes registram `time.perf_counter()`; passar `(qol, investments, conservative)` ao runner; assert ordem real é `conservative` < `qol` < `investments`.
   - `test_visibility_per_agent` — capturar `visibility.r2_partial_in_round` em cada chamada; assert `len == 0`, `1`, `2` respectivamente.
   - `test_visibility_includes_all_r1_messages` — assert `visibility.r1_messages == passed_r1`.
   - `test_runs_sequentially_not_in_parallel` — 3 sleeps de 0.5s; total ≥ 1.4s.
   - `test_missing_responds_to_becomes_failure` — Conservador retorna `AgentMessage(...responds_to=())`; assert failure(reason="missing_responds_to"); QoL recebe `r2_partial_in_round=()`; WARNING logado.
   - `test_invalid_message_becomes_failure` — `AgentMessageInvalidError` → failure(reason="invalid").
   - `test_arbitrary_exception_becomes_failure` — `RuntimeError` → failure(reason="exception").
   - `test_no_retry_on_failure`.
   - `test_should_run_r3_false_when_all_stances_unchanged`:
     - r1 = [conservative(against), qol(favorable), investments(against)].
     - r2 = [conservative(against, responds_to=qol/refute), qol(favorable, responds_to=conservative/concede), investments(against, responds_to=qol/refute)].
     - assert `result.should_run_r3 is False`.
   - `test_should_run_r3_false_when_stance_changed_but_no_refute` — Conservador muda de `against` para `favorable` em R2; nenhum agente em R2 marca `responds_to.type=refute` apontando Conservador → `False`.
   - `test_should_run_r3_true_when_stance_changed_and_refute_targets_changer` — Conservador muda; QoL em R2 marca `responds_to=[{agent: conservative, argument_idx: 0, type: refute}]` → `True`.
   - `test_should_run_r3_tolerant_to_missing_agents` — R1 só com 2 agentes; R2 idem (1 falhou); sem mudança detectável → `False`.
   - `test_runner_accepts_agents_in_any_order_but_executes_in_fixed_order`.
   - `test_run_round_2_persists_to_debate_session`:
     - Setup: cria debate via repo; popula `r1_messages` com 3 dicts via `AgentMessageMapper.to_json`.
     - Run: `DebateService(session).run_round_2(debate_id=..., agents=(c, q, i))`.
     - Recarrega; assert `r2_messages` é lista de 3 dicts.
   - `test_run_round_2_raises_when_r1_missing` — debate sem R1 → `ValueError`.
   - `test_run_round_2_raises_when_r1_empty` — `r1_messages=[]` → `ValueError`.

3. Rodar `.venv/bin/pytest tests/integration/debate/test_round_2.py -v` → **vermelho**.

**Pausa para aprovação.**

---

### Grupo 2 — Round2Runner (one agent, sequencial após 1)

**Tarefa:** Implementar `Round2Runner` puro.

1. Criar `polaris/debate/domain/services/round_2.py`:
   - Imports paralelos a `round_1.py` + `RespondsToRef`, `ResponseType` de `agent_message`.
   - Constants: `_FIXED_ORDER = (AgentName.conservative, AgentName.quality_of_life, AgentName.investments)`; `_REQUIRED_AGENTS = frozenset(_FIXED_ORDER)`.
   - `Round2Failure`, `Round2Result` (dataclasses como spec).
   - `class Round2Runner`:
     - `__init__`: valida cobertura como em `Round1Runner`. `self._by_name = {a.agent_name: a for a in agents}`; `self._ordered = tuple(self._by_name[n] for n in _FIXED_ORDER)`.
     - `run(self, *, snapshot, r1_messages, deadline_s=25.0)`:
       - `produced: list[AgentMessage] = []`.
       - `failures: list[Round2Failure] = []`.
       - Para cada agent em `self._ordered`:
         - `visibility = AgentVisibility(round=2, r1_messages=r1_messages, r2_partial_in_round=tuple(produced))`.
         - try `agent.decide(snapshot=snapshot, visibility=visibility, deadline_s=deadline_s)`.
         - Se levantou `AgentMessageInvalidError` → `failures.append(Round2Failure(agent=agent.agent_name, reason="invalid", detail=str(exc)))`; log WARNING.
         - Se levantou `Exception` → `failures.append(Round2Failure(reason="exception", ...))`; log WARNING.
         - Se retornou `msg` com `msg.responds_to == ()` → `failures.append(Round2Failure(reason="missing_responds_to", detail="empty responds_to in R2"))`; log WARNING.
         - Senão: `produced.append(msg)`.
       - `should_run_r3 = self._compute_should_run_r3(r1_messages, tuple(produced))`.
       - Retorna `Round2Result(messages=tuple(produced), failures=tuple(failures), should_run_r3=should_run_r3)`.
     - `_compute_should_run_r3(r1, r2) -> bool`:
       - `r1_by_agent = {m.agent: m for m in r1}`; `r2_by_agent = {m.agent: m for m in r2}`.
       - `changed = {a for a in r1_by_agent if a in r2_by_agent and r1_by_agent[a].stance != r2_by_agent[a].stance}`.
       - Se `not changed`: return `False`.
       - Para cada msg R2 (incluindo de quem mudou e de quem não mudou): se algum `r in msg.responds_to` tem `r.type == ResponseType.refute` e `r.agent in changed`: return `True`.
       - Else: return `False`.

2. Rodar testes do runner → **verde**.

---

### Grupo 3 — DebateService.run_round_2 + re-exports (one agent, sequencial após 2)

**Tarefa:** Wire na application service e expor.

1. Modificar `polaris/debate/service.py`:
   - Imports: `Round2Runner`, `Round2Result` de `domain.services.round_2`.
   - Adicionar método em `DebateService`:
     ```python
     def run_round_2(
         self, *, debate_id: str, agents: tuple[BaseAgent, ...]
     ) -> Round2Result:
         debate = self._repo.load(debate_id)
         if debate is None:
             raise ValueError(f"debate {debate_id} not found")
         if not debate.r1_messages:
             raise ValueError(f"debate {debate_id} has no R1 messages")
         r1 = tuple(AgentMessageMapper.from_json(d) for d in debate.r1_messages)
         runner = Round2Runner(agents=agents)
         result = runner.run(snapshot=debate.snapshot, r1_messages=r1)
         debate.r2_messages = [AgentMessageMapper.to_json(m) for m in result.messages]
         self._repo.save(debate)
         return result
     ```

2. Modificar `polaris/debate/__init__.py`:
   - Re-exportar `Round2Runner`, `Round2Result`, `Round2Failure`.

3. Rodar `.venv/bin/pytest tests/integration/debate/test_round_2.py -v` → **verde**.
4. Rodar `.venv/bin/pytest -q` (suite completa).
5. Rodar `.venv/bin/ruff check polaris tests` + `ruff format`.

---

## Condição de Conclusão

- Todos os critérios em `spec.md` satisfeitos.
- `.venv/bin/pytest tests/integration/debate -v` passa.
- `.venv/bin/pytest -q` passa.
- `.venv/bin/ruff check polaris tests migrations` passa.
- Atualizar `.specs/state.md`: feature 59 → `concluida`.
