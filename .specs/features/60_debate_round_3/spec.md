# Feature 60 — debate_round_3

## Objetivo

Implementar a **R3 (condicional)** do protocolo de debate ([PRD §6.4.2](../../prd.md#642-ordem-das-rodadas)): dispatcher análogo ao de R2 (sequencial, ordem fixa Conservador → QoL → Investimentos) que **só dispara quando o gatilho duplo é satisfeito** ([§6.4.2](../../prd.md#642-ordem-das-rodadas)):

1. Algum agente **mudou de stance** entre R1 e R2.
2. Outro agente em R2 marcou `responds_to.type == refute` apontando para o agente que mudou.

Sem o gatilho duplo, R3 não acontece — `Round3Runner.run` retorna `Round3Result(messages=(), failures=(), triggered=False)` sem chamar nenhum agente. Esta é a fonte authoritative do gate; o `should_run_r3` calculado pela feature 59 é informativo, mas o caller (orquestrador) chama `Round3Runner.run` independentemente — o runner refaz a verificação para garantir consistência.

Em R3, cada agente vê: snapshot + todas as mensagens de R1 + todas as mensagens de R2 + as mensagens R3 já produzidas nesta rodada. Mesmas validações de R2: `responds_to` obrigatório; mensagem inválida vira `Round3Failure(reason="invalid"|"exception"|"missing_responds_to")`.

R3 é a **última** rodada — cap de 3 rodadas em [§6.4.4](../../prd.md#644-critério-de-parada-triplo--qualquer-um-encerra). Não recalcula gatilho recursivo. Persiste em coluna nova `debate_session.r3_messages` (necessária migração Alembic).

---

## Referência nos Specs

- prd.md: §6.4.1 (705–745 — `responds_to` obrigatório em R3 também), §6.4.2 (746–766 — gatilho duplo de R3), §6.4.3 (767–776 — visibilidade R3 = "tudo acumulado"), §6.4.4 (777–784 — cap de 3 rodadas), §6.4.6 (799–809 — sem retry)
- schema.md: `debate_session` ganha coluna `r3_messages JSON` (nullable) — migration nova.
- tools.md: nenhuma — interna do orquestrador.
- use_cases.md: §6 ("R3 condicional (mudança de stance + refute)").

---

## Arquivos Envolvidos

**Criar:**

- `polaris/debate/domain/services/round_3.py`:
  - `@dataclass(frozen=True) class Round3Failure`: `agent: AgentName`; `reason: Literal["invalid", "exception", "missing_responds_to"]`; `detail: str`.
  - `@dataclass(frozen=True) class Round3Result`: `messages: tuple[AgentMessage, ...]`; `failures: tuple[Round3Failure, ...]`; `triggered: bool`.
  - `class Round3Runner`:
    - `__init__(self, *, agents: tuple[BaseAgent, ...])` — mesma validação de cobertura que R1/R2.
    - `run(self, *, snapshot, r1_messages, r2_messages, deadline_s=25.0) -> Round3Result`:
      - Calcula gatilho via `_should_trigger(r1_messages, r2_messages)`. Se `False`, retorna `Round3Result(messages=(), failures=(), triggered=False)` sem chamar agentes.
      - Caso contrário, executa sequencial em ordem fixa (mesmo pattern de R2). Cada `AgentVisibility(round=3, r1_messages=r1_messages, r2_messages=r2_messages, r2_partial_in_round=tuple(produced))` — note que para R3 o campo `r2_partial_in_round` carrega as mensagens **R3** já produzidas (consistência com como `BaseAgent._format_visibility` renderiza R3 na implementação atual: usa `r2_partial_in_round` como buffer da rodada corrente).
      - Validações idênticas a R2: `responds_to == ()` → failure(reason="missing_responds_to"); `AgentMessageInvalidError` → "invalid"; `Exception` → "exception". Não acumula inválida no contexto do próximo.
      - Retorna `Round3Result(messages=tuple(produced), failures=tuple(failures), triggered=True)`.
    - `_should_trigger(r1, r2) -> bool` — mesma lógica de `Round2Runner._compute_should_run_r3`. Considerar **extrair para função pura** em `polaris/debate/domain/services/_stance_change.py` reutilizável por features 59 e 60.

- `migrations/versions/0008_add_r3_messages_to_debate_session.py` — Alembic migration:
  - `op.add_column("debate_session", sa.Column("r3_messages", sa.JSON, nullable=True))` com `batch_alter_table` (SQLite).
  - `_COLUMNS_ADDED_LATER` em 0001 atualizado para incluir `("debate_session", "r3_messages")` (ver pattern em `notes.md` "Padrões reutilizáveis").

- `tests/integration/debate/test_round_3.py` — cobertura conforme critérios.

**Modificar:**

- `polaris/db/models/debate_session.py` — adicionar `r3_messages: Mapped[list | None] = mapped_column(JSON, nullable=True, default=None)`.
- `polaris/debate/domain/debate_session.py` — adicionar `r3_messages: list[Any] | None = None`.
- `polaris/debate/mapper.py::DebateSessionMapper.to_entity/to_model` — incluir `r3_messages` no round-trip.
- `polaris/debate/repository.py::create_with_snapshot` — inicializar `r3_messages=None`.
- `polaris/debate/service.py` — adicionar `DebateService.run_round_3`.
- `polaris/debate/__init__.py` — re-exportar `Round3Runner`, `Round3Result`, `Round3Failure`.
- `polaris/debate/domain/services/round_2.py` (refator opcional) — substituir `_compute_should_run_r3` por delegação ao helper compartilhado.

---

## Critérios de Aceitação

**Round3Runner — domain:**

- [ ] `Round3Runner.__init__` levanta erro de config quando agents não cobrem `{conservative, quality_of_life, investments}`.
- [ ] `Round3Runner.run` retorna `triggered=False, messages=(), failures=()` quando o gatilho duplo NÃO é satisfeito — **nenhum agente é chamado** (verificável via `fake.calls == []`).
- [ ] `Round3Runner.run` chama agentes na ordem fixa Conservador → QoL → Investimentos quando `triggered=True`.
- [ ] Cada chamada recebe `AgentVisibility(round=3, r1_messages=<R1>, r2_messages=<R2>, r2_partial_in_round=<R3 produzidas>)`.
- [ ] Validação `responds_to` obrigatório em R3: mensagem com `responds_to == ()` → failure(reason="missing_responds_to"); não entra no contexto do próximo.
- [ ] `AgentMessageInvalidError` → failure(reason="invalid"); `Exception` → failure(reason="exception"). Sem retry.
- [ ] Gatilho duplo computa-se só sobre `r1_messages` × `r2_messages` (não considera `r3_messages`); R3 é última rodada.
- [ ] Mesmo helper `_should_trigger`/`stance_change` é compartilhado com `Round2Runner.should_run_r3` — refatoração elimina duplicação.

**Schema:**

- [ ] Migration 0008 adiciona coluna `r3_messages JSON NULL` em `debate_session` via `batch_alter_table`.
- [ ] `_COLUMNS_ADDED_LATER` em 0001 inclui `("debate_session", "r3_messages")` para que tests com `Base.metadata.create_all` snapshot não pré-criem a coluna antes da migration.
- [ ] `DebateSessionModel.r3_messages` é `Mapped[list | None]` com `default=None`, `server_default=None` não necessário (nullable).
- [ ] `DebateSession.r3_messages: list[Any] | None = None` (dataclass field).
- [ ] `DebateSessionMapper` round-trips `r3_messages`.

**DebateService.run_round_3 — application:**

- [ ] `run_round_3(debate_id, agents) -> Round3Result`:
  - Carrega debate; raise `ValueError` se r1 ou r2 ausentes.
  - Reidrata r1 e r2 via `AgentMessageMapper.from_json`.
  - Instancia `Round3Runner(agents=agents)`; executa.
  - Persiste `result.messages` em `debate.r3_messages` (lista vazia se `triggered=False` é gravada como `[]`, não `None`, pra distinguir "rodou e veio vazia" de "ainda não rodou"). Decisão: **`None` = ainda não rodou; `[] = rodou (triggered=True ou False) sem mensagens válidas`**. Quando `triggered=False`, persiste `[]` na coluna.
  - Retorna `Round3Result`.
- [ ] **Não** chama `session.commit()`.
- [ ] **Não** instancia agentes internamente.

**Persistência:**

- [ ] Round-trip via `repository.load` reconstrói `r3_messages` (incluindo `[]` distinto de `None`).
- [ ] `debate.updated_at` muda após `run_round_3`.

**Testes (LLM mockado via FakeAgent):**

- [ ] `test_does_not_trigger_when_no_stance_change` — fakes seriam chamados se gate falhasse; assert `fake.calls == []`; `result.triggered is False`.
- [ ] `test_does_not_trigger_when_stance_changed_but_no_refute`.
- [ ] `test_triggers_when_stance_changed_and_refute_targets_changer`.
- [ ] `test_visibility_includes_r1_r2_and_r3_partial`.
- [ ] `test_runs_in_fixed_order_when_triggered`.
- [ ] `test_runs_sequentially`.
- [ ] `test_missing_responds_to_failure_in_r3`.
- [ ] `test_invalid_message_failure`.
- [ ] `test_arbitrary_exception_failure`.
- [ ] `test_no_retry_on_failure`.
- [ ] `test_run_round_3_persists_to_debate_session_when_triggered`.
- [ ] `test_run_round_3_persists_empty_list_when_not_triggered` — `debate.r3_messages == []` após call (não `None`).
- [ ] `test_run_round_3_raises_when_r1_or_r2_missing`.
- [ ] `test_migration_0008_upgrade_downgrade_clean` — fixture `integration_db_engine`; `alembic upgrade head` + `downgrade -1`; coluna `r3_messages` aparece e some.

---

## Fora do Escopo

- R1 paralela — feature 58.
- R2 sequencial — feature 59.
- `need_info` aggregation — feature 61.
- Checkpointer LangGraph + retomada — feature 62.
- Juiz determinístico (consome r1+r2+r3 quando r3 existe) — feature 63.
- Cap genérico de rodadas (R3 é a última no MVP, não há R4) — explicitado em [§6.4.4](../../prd.md#644-critério-de-parada-triplo--qualquer-um-encerra).
- Validação semântica de `responds_to` (que o `argument_idx` aponta para argumento existente em R2) — fora do MVP por [§6.4.1](../../prd.md#641-mensagem-estruturada-json-com-schema).
- Disparar R3 incrementalmente durante R2 — não, R3 só inicia após R2 completa.
- Persistir `triggered: bool` em coluna separada — fica derivável do par `(r2_messages, r3_messages)`; basta `[]` na coluna quando rodou sem mensagens.
