# Tasks — Feature 65: debate_timeouts

## Antes de Começar

Ler antes de escrever qualquer código:

- `CLAUDE.md` — convenções gerais; especificamente "Pydantic v2 obrigatório" (Settings).
- `.specs/features/65_debate_timeouts/spec.md` — contrato e critérios.
- `.specs/features/58_debate_round_1/spec.md` até `64_debate_formatter/spec.md` — esta feature wrappa todas elas com timeouts.
- `.specs/prd.md` §6.4.6 (799–809), §8 (1357–1372).
- `polaris/debate/agents/_base.py` — `BaseAgent.decide(snapshot, visibility, deadline_s)` (já aceita; precisa enforçar).
- `polaris/debate/domain/services/round_1.py`, `round_2.py`, `round_3.py` — runners; precisam wrapping de `Future.result(timeout=...)`.
- `polaris/debate/domain/exceptions.py` — onde adicionar `TimeBudgetExceededError`.
- `polaris/debate/service.py` — `DebateService.run_decision_graph` (feature 62; será wrappado).
- `polaris/debate/formatter/service.py` (feature 64).
- `polaris/config/settings.py` — adicionar 5 chaves.
- `tests/integration/debate/_fake_agent.py` — reusar.
- `.specs/notes.md` "Padrões reutilizáveis" e "Edge Cases" — sem retry em timeout, fallback gracioso em LLM.

---

## Plano de Execução

3 grupos. **TDD aplica**.

- **Grupo 1 (sequencial):** testes do orchestrator + per-call timeouts. **Pausa para aprovação.**
- **Grupo 2 (sequencial após 1):** Settings + DebateTimeouts + per-call timeout enforcement em runners + formatter wrap.
- **Grupo 3 (sequencial após 2):** DebateOrchestrator + global deadline + persistência abandoned + re-exports + nota em `notes.md`.

**Dependências:** features 58, 59, 60, 62, 63, 64 todas `concluida`.

---

### Grupo 1 — Testes (one agent)

**Tarefa:** Escrever testes antes da implementação.

1. Criar `tests/integration/debate/test_debate_timeouts.py`:
   - Imports: `DebateOrchestrator`, `DebateTimeouts`, `TimeBudgetExceededError`, `get_default_timeouts`, `DebateStatus`, `DebateSessionRepository`, `make_fake_agent`, `make_snapshot`.
   - Cobertura conforme `spec.md`:
     - Settings: 2 testes (`test_settings_loaded_from_env`, `test_get_default_timeouts_uses_settings`).
     - Per-call timeouts em runners: 4 testes.
     - Formatter timeout: 1 teste.
     - Orchestrator: 4 testes.

2. Padrões:
   - Para testar timeout: `time.sleep(deadline_s + 0.5)` no fake; `deadline_s` passado pequeno (e.g., 0.2).
   - Para `test_settings_loaded_from_env`: `monkeypatch.setenv("DEBATE_GLOBAL_DEADLINE_S", "10.0"); s = Settings(); assert s.debate_global_deadline_s == 10.0`.

3. Rodar `.venv/bin/pytest tests/integration/debate/test_debate_timeouts.py -v` → **vermelho**.

**Pausa para aprovação.**

---

### Grupo 2 — Settings + Timeouts + Per-call enforcement (one agent, sequencial após 1)

**Tarefa:** Adicionar config + DebateTimeouts + enforcer em cada runner.

1. Modificar `polaris/config/settings.py`:
   ```python
   debate_global_deadline_s: float = Field(default=150.0, gt=0)
   debate_r1_timeout_s: float = Field(default=45.0, gt=0)
   debate_r2_per_agent_timeout_s: float = Field(default=25.0, gt=0)
   debate_r3_per_agent_timeout_s: float = Field(default=25.0, gt=0)
   debate_formatter_timeout_s: float = Field(default=10.0, gt=0)
   ```

2. Criar `polaris/debate/timeouts.py`:
   ```python
   from dataclasses import dataclass

   from polaris.config.settings import get_settings


   @dataclass(frozen=True)
   class DebateTimeouts:
       global_deadline_s: float = 150.0
       r1_total_s: float = 45.0
       r2_per_agent_s: float = 25.0
       r3_per_agent_s: float = 25.0
       formatter_s: float = 10.0


   def get_default_timeouts() -> DebateTimeouts:
       s = get_settings()
       return DebateTimeouts(
           global_deadline_s=s.debate_global_deadline_s,
           r1_total_s=s.debate_r1_timeout_s,
           r2_per_agent_s=s.debate_r2_per_agent_timeout_s,
           r3_per_agent_s=s.debate_r3_per_agent_timeout_s,
           formatter_s=s.debate_formatter_timeout_s,
       )
   ```

3. Modificar `polaris/debate/domain/services/round_1.py`:
   - `Round1Failure.reason: Literal["invalid", "exception", "timeout"]`.
   - No `_invoke`, envolver `agent.decide(...)` em `Future.result(timeout=deadline_s)`:
     ```python
     def _invoke_with_timeout(agent: BaseAgent, deadline_s: float):
         with ThreadPoolExecutor(max_workers=1) as inner:
             fut = inner.submit(
                 agent.decide, snapshot=snapshot, visibility=visibility, deadline_s=deadline_s
             )
             try:
                 return ("ok", agent.agent_name, fut.result(timeout=deadline_s))
             except TimeoutError:
                 return ("timeout", agent.agent_name, f"exceeded {deadline_s}s")
             except AgentMessageInvalidError as exc:
                 return ("invalid", agent.agent_name, str(exc))
             except Exception as exc:
                 return ("exception", agent.agent_name, str(exc))
     ```
   - **Nota:** o pattern atual de R1 usa `ThreadPoolExecutor(max_workers=3)` com `ex.map(_invoke, agents)`. Modificar para um padrão que não anuncie timeout do executor inteiro mas sim por future individual: `futures = [ex.submit(...) for a in agents]`; iterar `f.result(timeout=deadline_s)` por future; tratar `TimeoutError` por future.

4. Modificar `polaris/debate/domain/services/round_2.py` e `round_3.py` análogo:
   - `Round{2,3}Failure.reason: Literal["invalid", "exception", "missing_responds_to", "timeout"]`.
   - Sequencial: `with ThreadPoolExecutor(max_workers=1) as inner: future = inner.submit(agent.decide, ...); future.result(timeout=deadline_s)` — em `TimeoutError` adiciona `Round{2,3}Failure(reason="timeout")` e segue para próximo agente.

5. Modificar `polaris/debate/formatter/service.py`:
   - Em `format(verdict, deadline_s=10.0)`, envolver `structured_output(...)` em `ThreadPoolExecutor + Future.result(timeout=deadline_s)`. `TimeoutError` cai no fallback (junto com outras exceções genéricas).

6. Rodar testes da feature 65 → parcialmente verde (per-call); orchestrator ainda vermelho.

**Convenções obrigatórias:**

- Sem retry após timeout.
- Threads em background podem continuar; aceito.
- `Future.result(timeout=...)` é a fronteira; agente não recebe sinal de cancelamento.

---

### Grupo 3 — DebateOrchestrator + global deadline (one agent, sequencial após 2)

**Tarefa:** Wrapper externo que enforça deadline global e marca `abandoned` em timeout.

1. Modificar `polaris/debate/domain/exceptions.py`:
   ```python
   class TimeBudgetExceededError(Exception):
       def __init__(self, *, elapsed_s: float, deadline_s: float, last_node: str | None) -> None:
           self.elapsed_s = elapsed_s
           self.deadline_s = deadline_s
           self.last_node = last_node
           super().__init__(
               f"debate exceeded deadline {deadline_s:.1f}s "
               f"(elapsed={elapsed_s:.1f}s, last_node={last_node})"
           )
   ```

2. Criar `polaris/debate/orchestrator.py`:
   ```python
   import time
   from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutTimeout
   from typing import Callable

   from sqlalchemy.orm import Session

   from polaris.db.enums import DebateStatus
   from polaris.debate.agents._base import BaseAgent
   from polaris.debate.domain.exceptions import TimeBudgetExceededError
   from polaris.debate.repository import DebateSessionRepository
   from polaris.debate.service import DebateService
   from polaris.debate.timeouts import DebateTimeouts, get_default_timeouts


   class DebateOrchestrator:
       def __init__(
           self,
           *,
           session_factory: Callable[[], Session],
           agents: tuple[BaseAgent, ...],
           judge_fn,
           formatter_fn,
           timeouts: DebateTimeouts | None = None,
       ) -> None:
           self._session_factory = session_factory
           self._agents = agents
           self._judge_fn = judge_fn
           self._formatter_fn = formatter_fn
           self._timeouts = timeouts or get_default_timeouts()

       def run_decision_with_timeout(self, *, debate_id: str):
           start = time.perf_counter()
           with ThreadPoolExecutor(max_workers=1) as ex:
               future = ex.submit(self._run_inner, debate_id)
               try:
                   return future.result(timeout=self._timeouts.global_deadline_s)
               except FutTimeout:
                   elapsed = time.perf_counter() - start
                   self._mark_abandoned(debate_id)
                   raise TimeBudgetExceededError(
                       elapsed_s=elapsed,
                       deadline_s=self._timeouts.global_deadline_s,
                       last_node=None,
                   )

       def _run_inner(self, debate_id: str):
           session = self._session_factory()
           try:
               return DebateService(session).run_decision_graph(
                   debate_id=debate_id,
                   agents=self._agents,
                   judge_fn=self._judge_fn,
                   formatter_fn=self._formatter_fn,
               )
           finally:
               session.close()

       def _mark_abandoned(self, debate_id: str) -> None:
           session = self._session_factory()
           try:
               repo = DebateSessionRepository(session)
               debate = repo.load(debate_id)
               if debate is None:
                   return
               debate.status = DebateStatus.abandoned
               repo.save(debate)
               session.commit()
           except Exception:
               session.rollback()
               raise
           finally:
               session.close()
   ```

3. Modificar `polaris/debate/__init__.py`:
   - Re-exportar `DebateOrchestrator`, `DebateTimeouts`, `TimeBudgetExceededError`, `get_default_timeouts`.

4. Atualizar `.specs/notes.md` na seção "Edge Cases Conhecidos":
   - Item: **Threads de background pós-timeout (feature 65).** `DebateOrchestrator.run_decision_with_timeout` chama `ThreadPoolExecutor.shutdown(wait=False)` no timeout — Python não cancela threads cooperativamente, então o thread interno pode continuar e gravar `r1/r2/r3_messages` em DB depois do `abandoned`. Marcação `abandoned` precede o thread terminar; subsequente `completed` pode sobrepor (race). Aceito no MVP; reescrita para asyncio é o caminho se virar problema.

5. Rodar `.venv/bin/pytest tests/integration/debate/test_debate_timeouts.py -v` → **verde**.
6. Rodar `.venv/bin/pytest -q` (suite completa).
7. Rodar `.venv/bin/ruff check polaris tests` + `ruff format`.

---

## Condição de Conclusão

- Todos os critérios em `spec.md` satisfeitos.
- `.venv/bin/pytest tests/integration/debate -v` passa.
- `.venv/bin/pytest -q` passa.
- `.venv/bin/ruff check polaris tests migrations` passa.
- Nota nova em `notes.md` sobre threads de background.
- Atualizar `.specs/state.md`: feature 65 → `concluida`.
