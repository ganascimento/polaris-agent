# Tasks — Feature 58: debate_round_1

## Antes de Começar

Ler antes de escrever qualquer código:

- `CLAUDE.md` — convenções gerais; especificamente:
  - "Camadas — controller / service / domain / repository" — `Round1Runner` é **domain service**, `DebateService.run_round_1` é **application service**; ambos pure-Python (sem ORM direto).
  - "Notas práticas DDD" — service não commita; repository abstrai DB; `to_model(entity, row=existing)` preserva relationships.
  - "LLM" — toda chamada via wrapper. Esta feature **não** chama LLM diretamente; só dispara `BaseAgent.decide`.
- `.specs/features/58_debate_round_1/spec.md` — contrato e critérios.
- `.specs/features/55_agent_conservative/spec.md` e `56_agent_quality_of_life/spec.md` — referência de mock de agentes (pattern `patch("polaris.debate.agents._base.structured_output", ...)`); aqui o pattern é **diferente**: criar `FakeAgent(BaseAgent)` subclasse com `decide` overridado para testar o runner em isolamento.
- `.specs/prd.md` §6.4.1 (705–745), §6.4.2 (746–766 — paralelismo justificativa), §6.4.3 (767–776), §6.4.6 (799–809 — sem retry).
- `polaris/debate/agents/_base.py` — `BaseAgent.decide`, `AgentVisibility`. **Não modificar.**
- `polaris/debate/domain/agent_message.py` — `AgentMessage`, `AgentName`.
- `polaris/debate/domain/exceptions.py` — adicionar `Round1ConfigError` aqui.
- `polaris/debate/repository.py` — `DebateSessionRepository.load/save`.
- `polaris/debate/mapper.py` — `AgentMessageMapper.to_json` (serialização para `r1_messages`).
- `polaris/debate/service.py` — onde adicionar `DebateService` (ou refatorar `SnapshotService` em separado, ver Tasks).
- `tests/integration/debate/_factories.py` — `make_snapshot` para fixtures.
- `tests/integration/debate/conftest.py` — fixture `integration_db_session`.
- `.specs/notes.md` seção "Padrões reutilizáveis" — pattern de mock LLM e `Mapper.to_model preserva relationships`.

---

## Plano de Execução

3 grupos. **TDD aplica** — runner é unidade testável com fakes determinísticos.

- **Grupo 1 (sequencial):** testes do `Round1Runner` (domain) + `DebateService.run_round_1` (application). **Pausa para aprovação.**
- **Grupo 2 (sequencial após 1):** `Round1Runner` em `polaris/debate/domain/services/round_1.py` + `Round1ConfigError` em `domain/exceptions.py`.
- **Grupo 3 (sequencial após 2):** `DebateService` em `polaris/debate/service.py` + re-exports em `polaris/debate/__init__.py`.

**Ordem é sequencial** porque o runner é dependência direta da service; a service não compila sem o runner.

**Dependências:** features 53 (snapshot), 54 (agent_message_schema), 55 (agent_conservative), 56 (agent_quality_of_life), 57 (agent_investments) todas `concluida`.

---

### Grupo 1 — Testes (one agent)

**Tarefa:** Escrever testes antes da implementação. `BaseAgent.decide` é fakeado via subclasse de teste.

1. Criar helper `tests/integration/debate/_fake_agent.py`:
   ```python
   class FakeAgent(BaseAgent):
       agent_name = AgentName.conservative  # override per instance
       system_prompt = "fake"

       def __init__(self, *, agent_name: AgentName, behavior, log_role: str = "fake") -> None:
           super().__init__(llm_factory=lambda role: None, log_role=log_role)
           self._behavior = behavior
           self.calls: list[AgentVisibility] = []
           type(self).agent_name = agent_name  # ClassVar override per test

       def decide(self, *, snapshot, visibility, deadline_s=25.0):
           self.calls.append(visibility)
           return self._behavior(snapshot, visibility)
   ```
   Use `behavior` callable que retorna `AgentMessage`, levanta `AgentMessageInvalidError`, `RuntimeError`, ou faz `time.sleep(...)` antes de retornar.

2. Criar `tests/integration/debate/test_round_1.py`. Cobertura mínima:
   - `test_runs_three_agents_in_parallel` — 3 fakes que `time.sleep(0.5)`; mede `time.perf_counter` diff < 1.0s.
   - `test_returns_messages_in_alphabetical_agent_order` — fakes que retornam mensagens com agentes `quality_of_life`, `conservative`, `investments` em ordem aleatória; `result.messages` ordem fixa `[conservative, investments, quality_of_life]`.
   - `test_invalid_message_becomes_failure_not_propagated` — fake do Conservador levanta `AgentMessageInvalidError(errors=[{"loc": "data_used", "msg": "empty"}])`; outras 2 ok; assert `len(messages)==2`, `len(failures)==1`, `failures[0].agent == AgentName.conservative`, `failures[0].reason == "invalid"`.
   - `test_arbitrary_exception_becomes_failure_not_propagated` — fake levanta `RuntimeError("boom")`; failure(reason="exception", detail contém "boom").
   - `test_all_three_failing_returns_empty_messages_with_three_failures`.
   - `test_visibility_is_round_1_with_no_prior_messages` — captura `visibility` em `fake.calls`; assert `round == 1` e tuplas vazias.
   - `test_config_error_when_wrong_agent_count`.
   - `test_config_error_on_duplicate_agents` — 2 fakes com `agent_name = conservative` + 1 com `quality_of_life` → `Round1ConfigError`.
   - `test_no_retry_on_invalid` — fake conta chamadas; `len(fake.calls) == 1`.
   - `test_warning_logged_on_failure` — fixture `log_sink` (loguru `add(StringIO)`); assert "WARNING" + "agent override" não está, mas "agent_name=conservative" + "reason=invalid" aparece (substring).
   - `test_run_round_1_persists_to_debate_session`:
     - Setup: `repo.create_with_snapshot(telegram_user_id=1, snapshot=make_snapshot())`.
     - Run: `DebateService(session).run_round_1(debate_id=debate.id, agents=(fake_c, fake_q, fake_i))`.
     - Recarregar via `repo.load(debate_id)`; assert `debate.r1_messages` é lista de 3 dicts com chaves `agent`, `round=1`, `stance`.
     - Assert `debate.updated_at` mudou.
   - `test_run_round_1_persists_empty_when_all_fail` — todos os 3 fakes raise; `r1_messages == []`.
   - `test_run_round_1_does_not_commit` — verificar via mock em `session.commit` (não chamado).
   - `test_run_round_1_raises_when_debate_not_found` — `ValueError`.

3. Rodar `.venv/bin/pytest tests/integration/debate/test_round_1.py -v`. Esperado: **vermelho** (módulos `polaris.debate.domain.services.round_1` e `DebateService` ainda não existem).

**Convenções obrigatórias:**

- LLM **nunca** chamado — `FakeAgent` substitui `BaseAgent.decide`.
- Código em inglês.
- Sem comentários óbvios.

**Pausa para aprovação.** Não implementar produção neste grupo.

---

### Grupo 2 — Round1Runner (one agent, sequencial após 1)

**Tarefa:** Implementar `Round1Runner` puro (domain service) + `Round1ConfigError`.

1. Modificar `polaris/debate/domain/exceptions.py`:
   - Adicionar `class Round1ConfigError(Exception): pass`.

2. Criar `polaris/debate/domain/services/round_1.py`:
   - Imports: `from concurrent.futures import ThreadPoolExecutor`; `from dataclasses import dataclass`; `from typing import Literal`; `from loguru import logger`; `from polaris.debate.agents._base import AgentVisibility, BaseAgent`; `from polaris.debate.domain.agent_message import AgentMessage, AgentName`; `from polaris.debate.domain.exceptions import AgentMessageInvalidError, Round1ConfigError`; `from polaris.debate.domain.snapshot import Snapshot`.
   - `_REQUIRED_AGENTS = frozenset({AgentName.conservative, AgentName.quality_of_life, AgentName.investments})`.
   - `@dataclass(frozen=True) class Round1Failure`: `agent: AgentName`; `reason: Literal["invalid", "exception"]`; `detail: str`.
   - `@dataclass(frozen=True) class Round1Result`: `messages: tuple[AgentMessage, ...]`; `failures: tuple[Round1Failure, ...]`.
   - `class Round1Runner`:
     - `__init__(self, *, agents: tuple[BaseAgent, ...]) -> None`:
       - Se `len(agents) != 3` → `Round1ConfigError("R1 requires exactly 3 agents")`.
       - `names = {a.agent_name for a in agents}`; se `names != _REQUIRED_AGENTS` → `Round1ConfigError(...)`.
       - `self._agents = agents`.
     - `run(self, *, snapshot: Snapshot, deadline_s: float = 45.0) -> Round1Result`:
       - `visibility = AgentVisibility(round=1)`.
       - Helper `_invoke(agent)`:
         ```python
         try:
             msg = agent.decide(snapshot=snapshot, visibility=visibility, deadline_s=deadline_s)
             return ("ok", agent.agent_name, msg)
         except AgentMessageInvalidError as exc:
             return ("invalid", agent.agent_name, str(exc))
         except Exception as exc:
             return ("exception", agent.agent_name, str(exc))
         ```
       - `with ThreadPoolExecutor(max_workers=3) as ex: results = list(ex.map(_invoke, self._agents))`.
       - Separa `ok` em `messages` e `invalid|exception` em `failures`. Loga `WARNING` para cada failure: `logger.warning("round 1 agent failure: agent_name={} reason={} detail={}", name.value, reason, detail)`.
       - Sort `messages` por `m.agent.value` (alfabética). Sort `failures` por `f.agent.value`.
       - Retorna `Round1Result(messages=tuple(messages), failures=tuple(failures))`.

3. Rodar `.venv/bin/pytest tests/integration/debate/test_round_1.py::test_runs_three_agents_in_parallel ...` (subset que cobre só o runner) → **verde**.

**Convenções obrigatórias:**

- Domain service: pure Python, zero ORM, zero `Session`.
- Sem retry.
- Sem comentários óbvios.

---

### Grupo 3 — DebateService.run_round_1 + re-exports (one agent, sequencial após 2)

**Tarefa:** Wire `Round1Runner` na application service e expor no pacote.

1. Modificar `polaris/debate/service.py`:
   - Adicionar imports: `Round1Runner`, `Round1Result` de `polaris.debate.domain.services.round_1`; `BaseAgent`; `DebateSessionRepository`; `AgentMessageMapper`.
   - `class DebateService`:
     ```python
     def __init__(self, session: Session) -> None:
         self._repo = DebateSessionRepository(session)

     def run_round_1(
         self, *, debate_id: str, agents: tuple[BaseAgent, ...]
     ) -> Round1Result:
         debate = self._repo.load(debate_id)
         if debate is None:
             raise ValueError(f"debate {debate_id} not found")
         runner = Round1Runner(agents=agents)
         result = runner.run(snapshot=debate.snapshot)
         debate.r1_messages = [AgentMessageMapper.to_json(m) for m in result.messages]
         self._repo.save(debate)
         return result
     ```
   - `SnapshotService` segue inalterada.

2. Modificar `polaris/debate/__init__.py`:
   - Adicionar imports: `Round1Failure`, `Round1Result`, `Round1Runner` de `domain.services.round_1`; `Round1ConfigError` de `domain.exceptions`; `DebateService` de `service`.
   - Adicionar em `__all__` (ordenado alfabeticamente).

3. Rodar `.venv/bin/pytest tests/integration/debate/test_round_1.py -v` → **verde**.
4. Rodar `.venv/bin/pytest -q` (suite completa) — sem regressão.
5. Rodar `.venv/bin/ruff check polaris tests` → sem erros.
6. Rodar `.venv/bin/ruff format polaris tests`.

**Convenções obrigatórias:**

- Application service não chama `session.commit()`.
- Application service não importa ORM `Model` direto.
- `r1_messages` persistido como `list[dict]` (não `tuple`) — JSON-serializável.

---

## Condição de Conclusão

- Todos os critérios de aceitação em `spec.md` satisfeitos.
- `.venv/bin/pytest tests/integration/debate -v` passa.
- `.venv/bin/pytest -q` (suite completa) passa.
- `.venv/bin/ruff check polaris tests migrations` passa.
- Atualizar `.specs/state.md`: feature 58 → `concluida`.
