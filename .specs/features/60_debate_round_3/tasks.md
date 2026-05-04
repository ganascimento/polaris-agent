# Tasks — Feature 60: debate_round_3

## Antes de Começar

Ler antes de escrever qualquer código:

- `CLAUDE.md` — convenções gerais; especificamente "Convenções de código" (Alembic alongside, batch_alter_table) e "Notas práticas DDD".
- `.specs/features/60_debate_round_3/spec.md` — contrato e critérios.
- `.specs/features/58_debate_round_1/spec.md` e `.specs/features/59_debate_round_2/spec.md` — pattern dos runners; lógica `should_run_r3` da feature 59 será refatorada para helper compartilhado.
- `.specs/prd.md` §6.4.1 (705–745), §6.4.2 (746–766 — gatilho duplo), §6.4.3 (767–776), §6.4.4 (777–784), §6.4.6 (799–809).
- `.specs/schema.md` — `debate_session` (linhas 191–205); coluna `r3_messages` é nova.
- `polaris/db/models/debate_session.py` — onde adicionar `Mapped[list | None]`.
- `polaris/debate/domain/debate_session.py` — adicionar campo na dataclass.
- `polaris/debate/mapper.py::DebateSessionMapper` — round-trip da coluna nova.
- `polaris/debate/repository.py` — `create_with_snapshot` atualiza inicialização.
- `polaris/debate/service.py` — onde adicionar `run_round_3`.
- `polaris/debate/domain/services/round_2.py` (criado pela feature 59) — `_compute_should_run_r3` será extraído.
- `migrations/versions/` — convenção de naming `0008_*.py`; padrão `batch_alter_table`. Ver `migrations/versions/0001_initial.py` para `_COLUMNS_ADDED_LATER`.
- `tests/integration/debate/_fake_agent.py` (feature 58) — reusar.
- `tests/integration/conftest.py` — fixtures `integration_db`, `integration_db_engine`, `integration_db_session`.
- `.specs/notes.md` "Padrões reutilizáveis" — pattern da migration `_COLUMNS_ADDED_LATER`.

---

## Plano de Execução

4 grupos. **TDD aplica** — cada peça (helper de stance_change, runner, service, schema) é testável.

- **Grupo 1 (sequencial):** testes de `Round3Runner` + `DebateService.run_round_3` + helper `_stance_change` + migration 0008. **Pausa para aprovação.**
- **Grupo 2 (sequencial após 1):** schema (model + dataclass + mapper + migration 0008 + `_COLUMNS_ADDED_LATER` em 0001).
- **Grupo 3 (sequencial após 2):** helper compartilhado `_stance_change` + `Round3Runner` (e refatoração de `Round2Runner` para reusar o helper).
- **Grupo 4 (sequencial após 3):** `DebateService.run_round_3` + re-exports.

**Dependências:** features 53–59 todas `concluida`.

---

### Grupo 1 — Testes (one agent)

**Tarefa:** Escrever testes antes da implementação.

1. Criar `tests/integration/debate/test_round_3.py`:
   - Fixtures: reusar `integration_db_session`, `_make_msg`, `FakeAgent`.
   - Testes do gate:
     - `test_does_not_trigger_when_no_stance_change` — r1 e r2 com stances iguais; runner não chama nenhum agente; `triggered=False`.
     - `test_does_not_trigger_when_stance_changed_but_no_refute`.
     - `test_triggers_when_stance_changed_and_refute_targets_changer`.
   - Testes de execução (quando `triggered=True`):
     - `test_visibility_includes_r1_r2_and_r3_partial`.
     - `test_runs_in_fixed_order_when_triggered`.
     - `test_runs_sequentially` — sleeps de 0.5s; total ≥ 1.4s.
     - `test_missing_responds_to_failure_in_r3`.
     - `test_invalid_message_failure`.
     - `test_arbitrary_exception_failure`.
     - `test_no_retry_on_failure`.
   - Testes de service:
     - `test_run_round_3_persists_to_debate_session_when_triggered` — depois de save, `r3_messages` é list de N dicts.
     - `test_run_round_3_persists_empty_list_when_not_triggered` — `r3_messages == []` (não `None`).
     - `test_run_round_3_raises_when_r1_or_r2_missing` — `ValueError`.
   - Testes de schema:
     - `test_debate_session_round_trip_with_r3_messages` — cria DebateSession via repo, popula `r3_messages = [...]`, save + load, igualdade preservada.
     - `test_debate_session_round_trip_with_r3_messages_none` — `r3_messages=None` round-trip preservado.
   - Teste de migration:
     - `test_migration_0008_adds_r3_messages_column`:
       ```python
       from alembic.config import Config
       from alembic import command
       cfg = Config("alembic.ini")
       cfg.set_main_option("sqlalchemy.url", url_from_engine)
       command.upgrade(cfg, "head")
       insp = inspect(engine)
       assert "r3_messages" in {c["name"] for c in insp.get_columns("debate_session")}
       command.downgrade(cfg, "-1")
       insp = inspect(engine)
       assert "r3_messages" not in {c["name"] for c in insp.get_columns("debate_session")}
       ```

2. Criar `tests/unit/debate/test_stance_change.py`:
   - Cobre `_should_trigger(r1, r2) -> bool` puro:
     - Sem mudança → False.
     - Mudança sem refute → False.
     - Mudança + refute apontando o mudou → True.
     - Mudança + refute apontando outro → False.
     - Tolerante a agente faltando em r1 → False.
     - Tolerante a agente faltando em r2 → False.
     - r1 ou r2 vazio → False.

3. Rodar `.venv/bin/pytest tests/integration/debate/test_round_3.py tests/unit/debate/test_stance_change.py -v` → **vermelho**.

**Pausa para aprovação.**

---

### Grupo 2 — Schema (one agent, sequencial após 1)

**Tarefa:** Adicionar coluna `r3_messages` em `debate_session`.

1. Modificar `polaris/db/models/debate_session.py`:
   - Adicionar `r3_messages: Mapped[list | None] = mapped_column(JSON, nullable=True, default=None)`.

2. Modificar `polaris/debate/domain/debate_session.py`:
   - Adicionar `r3_messages: list[Any] | None = None` no dataclass.

3. Modificar `polaris/debate/mapper.py::DebateSessionMapper`:
   - `to_entity`: `r3_messages=model.r3_messages`.
   - `to_model`: `target.r3_messages = entity.r3_messages`.

4. Modificar `polaris/debate/repository.py::create_with_snapshot`:
   - Inicializar `r3_messages=None` no construtor de `DebateSession`.

5. Criar `migrations/versions/0008_add_r3_messages_to_debate_session.py`:
   ```python
   """add r3_messages to debate_session

   Revision ID: 0008
   Revises: 0007
   Create Date: ...
   """
   from alembic import op
   import sqlalchemy as sa

   revision = "0008"
   down_revision = "<previous head>"
   branch_labels = None
   depends_on = None


   def upgrade() -> None:
       with op.batch_alter_table("debate_session") as batch:
           batch.add_column(sa.Column("r3_messages", sa.JSON(), nullable=True))


   def downgrade() -> None:
       with op.batch_alter_table("debate_session") as batch:
           batch.drop_column("r3_messages")
   ```
   - Rodar `.venv/bin/alembic heads` para confirmar `down_revision`.

6. Atualizar `_COLUMNS_ADDED_LATER` em `migrations/versions/0001_initial.py`:
   - Adicionar `("debate_session", "r3_messages")` na lista (ver pattern em `notes.md`).

7. Rodar testes de schema/migration → **verde**.

**Convenções obrigatórias:**

- `batch_alter_table` (SQLite friendly).
- `_COLUMNS_ADDED_LATER` atualizado.
- Sem `Base.metadata.create_all` na migration nova.

---

### Grupo 3 — Helper + Round3Runner (one agent, sequencial após 2)

**Tarefa:** Implementar helper compartilhado e `Round3Runner`. Refatorar `Round2Runner` para reusar.

1. Criar `polaris/debate/domain/services/_stance_change.py`:
   ```python
   from polaris.debate.domain.agent_message import AgentMessage, ResponseType


   def detect_stance_change_with_refute(
       r1_messages: tuple[AgentMessage, ...],
       r2_messages: tuple[AgentMessage, ...],
   ) -> bool:
       r1_by_agent = {m.agent: m for m in r1_messages}
       r2_by_agent = {m.agent: m for m in r2_messages}
       changed = {
           a for a in r1_by_agent
           if a in r2_by_agent and r1_by_agent[a].stance != r2_by_agent[a].stance
       }
       if not changed:
           return False
       for msg in r2_messages:
           for r in msg.responds_to:
               if r.type is ResponseType.refute and r.agent in changed:
                   return True
       return False
   ```

2. Refatorar `polaris/debate/domain/services/round_2.py`:
   - Substituir `_compute_should_run_r3` pelo import + delegação ao `detect_stance_change_with_refute`.

3. Criar `polaris/debate/domain/services/round_3.py`:
   - Estrutura paralela a `round_2.py`. Diferenças:
     - `run` recebe `r1_messages` **e** `r2_messages`.
     - Primeira ação: `if not detect_stance_change_with_refute(r1_messages, r2_messages): return Round3Result(messages=(), failures=(), triggered=False)`.
     - Loop sequencial: `visibility = AgentVisibility(round=3, r1_messages=r1_messages, r2_messages=r2_messages, r2_partial_in_round=tuple(produced))`.
     - Mesma validação de `responds_to == ()` → failure(reason="missing_responds_to").
     - Retorna `Round3Result(messages=tuple(produced), failures=tuple(failures), triggered=True)`.

4. Rodar testes de runner → **verde**. Confirmar que testes de feature 59 (`test_should_run_r3_*`) continuam verdes após refator.

---

### Grupo 4 — DebateService.run_round_3 + re-exports (one agent, sequencial após 3)

**Tarefa:** Wire na application service e expor.

1. Modificar `polaris/debate/service.py`:
   ```python
   def run_round_3(
       self, *, debate_id: str, agents: tuple[BaseAgent, ...]
   ) -> Round3Result:
       debate = self._repo.load(debate_id)
       if debate is None:
           raise ValueError(f"debate {debate_id} not found")
       if not debate.r1_messages:
           raise ValueError(f"debate {debate_id} has no R1 messages")
       if not debate.r2_messages:
           raise ValueError(f"debate {debate_id} has no R2 messages")
       r1 = tuple(AgentMessageMapper.from_json(d) for d in debate.r1_messages)
       r2 = tuple(AgentMessageMapper.from_json(d) for d in debate.r2_messages)
       runner = Round3Runner(agents=agents)
       result = runner.run(snapshot=debate.snapshot, r1_messages=r1, r2_messages=r2)
       debate.r3_messages = [AgentMessageMapper.to_json(m) for m in result.messages]
       self._repo.save(debate)
       return result
   ```
   - Decisão: persiste `[]` quando `triggered=False` ou messages vazias; **não** persiste `None` (não-rodou). `None` é o estado inicial vindo do `create_with_snapshot`.

2. Modificar `polaris/debate/__init__.py`:
   - Re-exportar `Round3Runner`, `Round3Result`, `Round3Failure`, `detect_stance_change_with_refute`.

3. Rodar `.venv/bin/pytest tests/integration/debate tests/unit/debate -v` → **verde**.
4. Rodar `.venv/bin/pytest -q` (suite completa).
5. Rodar `.venv/bin/ruff check polaris tests migrations` + `ruff format`.

---

## Condição de Conclusão

- Todos os critérios em `spec.md` satisfeitos.
- `.venv/bin/pytest tests/integration/debate tests/unit/debate -v` passa.
- `.venv/bin/pytest -q` passa.
- `.venv/bin/ruff check polaris tests migrations` passa.
- `.venv/bin/alembic upgrade head` + `downgrade -1` rodam limpos.
- Atualizar `.specs/state.md`: feature 60 → `concluida`.
