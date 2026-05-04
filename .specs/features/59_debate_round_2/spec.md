# Feature 59 — debate_round_2

## Objetivo

Implementar a **R2 (sequencial, ordem fixa)** do protocolo de debate ([PRD §6.4.2](../../prd.md#642-ordem-das-rodadas)): dispatcher que recebe os 3 agentes e as mensagens de R1 já produzidas e executa **Conservador → Qualidade de Vida → Investimentos** sequencialmente. Cada agente, na sua vez, vê: (a) snapshot, (b) as 3 mensagens de R1, (c) as mensagens R2 que já foram produzidas nesta rodada por agentes que falaram antes (`r2_partial_in_round`).

Validação adicional de R2 ([§6.4.1](../../prd.md#641-mensagem-estruturada-json-com-schema)): `responds_to` é **obrigatório em R2** (sinal de talk-past); mensagem com `responds_to == ()` é **descartada como `Round2Failure(reason="missing_responds_to")`**, mesmo tratamento de mensagem malformada. Validação semântica do `responds_to` (apontar argumento existente) é **estrutural apenas** no MVP.

Avalia o **critério de parada** ([§6.4.4](../../prd.md#644-critério-de-parada-triplo--qualquer-um-encerra)) ao fim de R2 e expõe `should_run_r3: bool` no result — caller (orquestrador) decide se dispara R3 (feature 60).

Persiste em `debate_session.r2_messages`. Esta feature **destrava** features 60 (R3 condicional), 63 (juiz determinístico).

---

## Referência nos Specs

- prd.md: §6.4.1 (705–745 — `responds_to` obrigatório em R2/R3, validação estrutural apenas), §6.4.2 (746–766 — ordem fixa Conservador → QoL → Investimentos), §6.4.3 (767–776 — visibilidade R2), §6.4.4 (777–784 — critério de parada triplo), §6.4.6 (799–809 — sem retry, malformada vira parcial)
- schema.md: `debate_session.r2_messages` (JSON array de dicts; pode estar parcial se pausado por feature 61)
- tools.md: nenhuma — R2 é interna do orquestrador
- use_cases.md: §6 ("R2 sequencial com responds_to")

---

## Arquivos Envolvidos

**Criar:**

- `polaris/debate/domain/services/round_2.py`:
  - `_FIXED_ORDER: tuple[AgentName, ...] = (AgentName.conservative, AgentName.quality_of_life, AgentName.investments)`.
  - `@dataclass(frozen=True) class Round2Failure`: `agent: AgentName`; `reason: Literal["invalid", "exception", "missing_responds_to"]`; `detail: str`.
  - `@dataclass(frozen=True) class Round2Result`: `messages: tuple[AgentMessage, ...]` (em ordem fixa Conservador → QoL → Investimentos); `failures: tuple[Round2Failure, ...]`; `should_run_r3: bool`.
  - `class Round2Runner`:
    - `__init__(self, *, agents: tuple[BaseAgent, ...])` — valida cobertura de `_REQUIRED_AGENTS` (mesmo de R1); resort interno para que `self._ordered = (conservative_agent, qol_agent, investments_agent)`.
    - `run(self, *, snapshot: Snapshot, r1_messages: tuple[AgentMessage, ...], deadline_s: float = 25.0) -> Round2Result` — itera `_ordered` sequencialmente; cada chamada constrói `AgentVisibility(round=2, r1_messages=r1_messages, r2_partial_in_round=tuple(produced))`; ao receber mensagem, valida `responds_to` não-vazio (descarta com failure se vazio); inclui apenas mensagens válidas em `r2_partial_in_round` para o próximo. Não acumula mensagem inválida no contexto do próximo (justificativa: contaminação reduzida; talk-past detectada no agente seguinte fica preservada).
    - Calcula `should_run_r3` no fim: `True` apenas se houver mensagem em R1 e R2 do mesmo agente cuja `stance` mudou (R1 vs R2) **E** outro agente em R2 marcou `responds_to.type == refute` apontando o agente que mudou. **Esta verificação é re-executada em feature 60** (gate explícito); aqui é uma sinalização para o caller, não authoritative.
- `polaris/debate/service.py` (modificar):
  - Adicionar `DebateService.run_round_2(self, *, debate_id: str, agents: tuple[BaseAgent, ...]) -> Round2Result`:
    - Carrega debate; raise `ValueError` se `r1_messages` for `None` ou vazio (R2 só roda após R1 completa).
    - Reidrata `r1_messages` via `AgentMessageMapper.from_json` para domínio.
    - Instancia `Round2Runner(agents=agents)`; executa `runner.run(snapshot=debate.snapshot, r1_messages=...)`.
    - Persiste `result.messages` em `debate.r2_messages` como `list[dict]`.
    - Retorna `Round2Result`.
- `tests/integration/debate/test_round_2.py` — cobertura conforme critérios.

**Modificar:**

- `polaris/debate/__init__.py` — re-exportar `Round2Runner`, `Round2Result`, `Round2Failure`.
- `polaris/debate/domain/exceptions.py` — adicionar `Round2ConfigError(Exception)` se necessário (paralelo ao `Round1ConfigError`).

---

## Critérios de Aceitação

**Round2Runner — domain:**

- [ ] `Round2Runner.__init__` levanta erro de config quando agents não cobrem `{conservative, quality_of_life, investments}` exatamente.
- [ ] `Round2Runner.run` chama agentes na ordem fixa **Conservador → QoL → Investimentos** independente da ordem em que foram passados ao construtor.
- [ ] Execução é **sequencial** (não paralela). Verificável: 3 fakes que registram `time.perf_counter()` no `decide`; assert `t_qol > t_conservative` e `t_investments > t_qol`.
- [ ] Cada chamada recebe `AgentVisibility(round=2, r1_messages=<3 R1>, r2_partial_in_round=<R2 produzidas até o momento>)`. Conservador vê `r2_partial_in_round=()`; QoL vê `(conservative_r2,)`; Investimentos vê `(conservative_r2, qol_r2)`.
- [ ] Mensagem com `responds_to == ()` é descartada com `Round2Failure(reason="missing_responds_to")` e log `WARNING`. **Não** entra em `r2_partial_in_round` do próximo agente.
- [ ] `AgentMessageInvalidError` → `Round2Failure(reason="invalid")`. Outras `Exception` → `reason="exception"`. Sem retry.
- [ ] `result.messages` em ordem fixa Conservador → QoL → Investimentos (apenas válidas; ausentes saltam posição — não há padding).

**Critério de parada (`should_run_r3`):**

- [ ] `should_run_r3 = False` quando todos os agentes que falaram em R1 mantêm a mesma `stance` em R2 (sem mudança).
- [ ] `should_run_r3 = False` quando há mudança de stance mas nenhum `responds_to.type == refute` em R2 aponta o agente que mudou.
- [ ] `should_run_r3 = True` quando ambas condições são verdadeiras (mudança + refute pendente).
- [ ] Quando R1 ou R2 tem agente faltando (failure), o cálculo é tolerante: só compara stances de agentes presentes em ambas. Sem agentes presentes em ambas → `should_run_r3 = False`.

**DebateService.run_round_2 — application:**

- [ ] Levanta `ValueError` quando `debate.r1_messages` é `None` ou `[]`.
- [ ] Reidrata `r1_messages` via `AgentMessageMapper.from_json` antes de passar ao runner.
- [ ] Persiste `result.messages` em `debate.r2_messages` como `list[dict]` via `AgentMessageMapper.to_json`.
- [ ] **Não** chama `session.commit()`.
- [ ] **Não** instancia agentes internamente.

**Persistência:**

- [ ] Round-trip: `repository.load` reconstrói `r2_messages` em domínio com igualdade estrutural (campos `agent`, `round=2`, `stance`, `responds_to`).
- [ ] `debate.updated_at` mudou após `run_round_2`.

**Testes (LLM mockado via FakeAgent):**

- [ ] `test_runs_in_fixed_order` — fakes registram timestamp; assert ordem.
- [ ] `test_visibility_per_agent` — capturar `visibility` em cada fake; assert `r2_partial_in_round` cresce 0 → 1 → 2.
- [ ] `test_runs_sequentially_not_in_parallel` — 3 sleeps de 0.5s; total ≥ 1.4s (não paralelo).
- [ ] `test_missing_responds_to_becomes_failure` — fake do Conservador retorna mensagem com `responds_to=()`; assert `failures[0].reason == "missing_responds_to"`; QoL recebe `r2_partial_in_round=()` (não vê a inválida); WARNING logado.
- [ ] `test_invalid_message_becomes_failure_not_propagated`.
- [ ] `test_arbitrary_exception_becomes_failure_not_propagated`.
- [ ] `test_no_retry_on_failure` — fake conta chamadas; `len == 1`.
- [ ] `test_should_run_r3_false_when_all_stances_unchanged`.
- [ ] `test_should_run_r3_false_when_stance_changed_but_no_refute`.
- [ ] `test_should_run_r3_true_when_stance_changed_and_refute_targets_changer`.
- [ ] `test_should_run_r3_tolerant_to_missing_agents` — R1 só tem 2 agentes (Conservador failed); R2 idem; sem mudança detectável → `False`.
- [ ] `test_run_round_2_persists_to_debate_session`.
- [ ] `test_run_round_2_raises_when_r1_missing`.
- [ ] `test_runner_accepts_agents_in_any_order_but_executes_in_fixed_order` — passar `(qol, investments, conservative)` ao runner; ainda executa Conservador primeiro.

---

## Fora do Escopo

- R1 paralela — feature 58.
- R3 condicional — feature 60 (esta feature **calcula** `should_run_r3` mas o gate authoritative + dispatch fica em 60).
- `need_info` aggregation entre rodadas — feature 61.
- Persistência incremental durante R2 (commit por agente) — fora do MVP; persiste só ao fim do `run_round_2`.
- Validação semântica do `responds_to` (que o índice apontado realmente existe + se o argumento é refutável) — fora do MVP por decisão de [§6.4.1](../../prd.md#641-mensagem-estruturada-json-com-schema).
- Pausa do debate por `need_info` durante R2 — feature 61 (faz a pausa **antes** de R2 começar, com base nos missing_info de R1).
- Juiz determinístico — feature 63.
- Formatter LLM — feature 64.
- Deadline global de 150s — feature 65.
