# Feature 65 — debate_timeouts

## Objetivo

Aplicar **timeouts hierárquicos** ao ciclo completo de debate ([PRD §6.4.6](../../prd.md#646-casos-degenerados-comportamento-esperado), [§8](../../prd.md#8-requisitos-não-funcionais)):

- **Deadline global de 150s** para qualquer operação iniciada via chat (NFR §8). Se o ciclo `R1 → aggregate → R2 → R3 → judge → format` exceder 150s, o orquestrador aborta amigavelmente — usuário recebe mensagem de "tempo esgotado, tente reformular" e o debate é marcado como `abandoned`.
- **Per-call timeouts** menores derivados do deadline:
  - R1 paralela: **45s** (3 agentes em paralelo, vence o mais lento).
  - R2 sequencial: **25s por agente** (até 75s no total para os 3).
  - R3 sequencial: **25s por agente** (até 75s no total).
  - Formatter: **10s**.
  - Margem para persistência + Telegram: **resto** (~10–15s).
- **Sem retry em timeout** ([§6.4.6](../../prd.md#646-casos-degenerados-comportamento-esperado)) — uma chamada lenta já ameaça o teto.
- **Mensagem timeout = mensagem malformada** — runner descarta e juiz roda com 2/3 (já implementado parcialmente nas features 58/59/60).

Esta feature **wraps** o `DebateService.run_decision_graph` (feature 62) com `asyncio.wait_for(..., timeout=150)`, e aplica timeouts por chamada via passing `deadline_s` para os runners (já aceitam como parâmetro). Configura também `Settings` com os valores defaults (parametrizáveis via env). Decisão final do MVP: **bloqueio do graph com `concurrent.futures.ThreadPoolExecutor` + `Future.result(timeout=...)`** ao invés de asyncio (graph já é síncrono nas features 58–62; converter para asyncio é uma reescrita maior fora do escopo).

Esta feature **fecha o protocolo de debate**: destrava feature 38 (`evaluate_purchase`) e o caso de uso §9.4 (avaliação de compra completa via chat).

---

## Referência nos Specs

- prd.md: §6.4.6 (799–809 — "Agente timeout — debate respeita deadline global de 150s; chamadas individuais recebem timeouts menores; sem retry"), §6.4.7 (810–851 — fluxo completo), §8 (1357–1372 — "Performance. Teto de 150s pra qualquer operação iniciada via chat"), §6.4.4 (777–784 — critério de parada)
- schema.md: nada novo. `debate_session.status` já tem `abandoned` (feature 61).
- tools.md: tool `evaluate_purchase` (feature 38) consumirá esta camada.
- use_cases.md: §6 ("Deadline global 150s por operação de chat, com timeouts menores por chamada de agente; falha amigável direta se estourar")

---

## Arquivos Envolvidos

**Criar:**

- `polaris/debate/timeouts.py`:
  - `@dataclass(frozen=True) class DebateTimeouts`:
    - `global_deadline_s: float = 150.0`
    - `r1_total_s: float = 45.0`
    - `r2_per_agent_s: float = 25.0`
    - `r3_per_agent_s: float = 25.0`
    - `formatter_s: float = 10.0`
  - `def get_default_timeouts() -> DebateTimeouts` — lê `Settings` (env override), retorna `DebateTimeouts(...)`.
- `polaris/debate/orchestrator.py` (ou estender `service.py`):
  - `class TimeBudgetExceededError(Exception)`:
    - `def __init__(self, *, elapsed_s: float, deadline_s: float, last_node: str | None)`.
  - `class DebateOrchestrator`:
    - `__init__(self, session_factory, agents, judge_fn, formatter_fn, timeouts: DebateTimeouts | None = None)`.
    - `def run_decision_with_timeout(self, *, debate_id: str) -> DebateGraphState`:
      - `executor = ThreadPoolExecutor(max_workers=1)`.
      - `future = executor.submit(self._run_inner, debate_id)`.
      - try: `result = future.result(timeout=self._timeouts.global_deadline_s)`.
      - except `concurrent.futures.TimeoutError`: marca debate como `abandoned` em DB; raise `TimeBudgetExceededError`.
      - finally: `executor.shutdown(wait=False)` (não bloqueia o caller esperando o thread terminar).
      - **Nota crítica:** thread em background pode continuar rodando após timeout (Python não interrompe threads). Decisão MVP: aceitamos isso porque (a) o thread vai eventualmente terminar e gravar no DB, mas o caller já respondeu ao usuário; (b) marcação de `abandoned` no DB se sobrepõe à marcação posterior do thread. Trade-off documentado em `notes.md`.
    - `_run_inner(self, debate_id) -> DebateGraphState`: chama `DebateService(session).run_decision_graph(...)` com agents/timeouts injetados.
- `tests/integration/debate/test_debate_timeouts.py` — cobertura conforme critérios.

**Modificar:**

- `polaris/config/settings.py` — adicionar:
  - `debate_global_deadline_s: float = Field(default=150.0, gt=0)`
  - `debate_r1_timeout_s: float = Field(default=45.0, gt=0)`
  - `debate_r2_per_agent_timeout_s: float = Field(default=25.0, gt=0)`
  - `debate_r3_per_agent_timeout_s: float = Field(default=25.0, gt=0)`
  - `debate_formatter_timeout_s: float = Field(default=10.0, gt=0)`
- `polaris/debate/domain/services/round_1.py`, `round_2.py`, `round_3.py` — atualizar `run(...)` para passar `deadline_s` aos agentes (já aceita; valida que é propagado).
- `polaris/debate/agents/_base.py` — `BaseAgent.decide` recebe `deadline_s: float` (já aceita); aplicar `concurrent.futures` wrapping internamente para enforcar:
  - **Decisão de implementação:** R1 paralela já roda com `ThreadPoolExecutor(max_workers=3)`; envolver `Future.result(timeout=deadline_s)` no `_invoke` callback. Em R2/R3 (sequenciais), envolver chamada individual em `ThreadPoolExecutor(max_workers=1) + Future.result(timeout=deadline_s)`.
  - Timeout vira failure no runner (mesmo tratamento de `Exception`), reason `"timeout"`. Adicionar literal `"timeout"` aos `Round{1,2,3}Failure.reason`.
- `polaris/debate/formatter/service.py` — wrap `structured_output` em ThreadPoolExecutor + timeout = `formatter_s`; em timeout cai no fallback.
- `polaris/debate/__init__.py` — re-exportar `DebateOrchestrator`, `DebateTimeouts`, `TimeBudgetExceededError`, `get_default_timeouts`.

---

## Critérios de Aceitação

**Settings:**

- [ ] 5 novas chaves em `Settings` com defaults dos valores spec; cada uma override-ável via env.
- [ ] `get_default_timeouts()` retorna `DebateTimeouts` populado com os valores correntes do `Settings`.

**Per-call timeouts:**

- [ ] `Round1Runner.run(snapshot=..., deadline_s=45)`: agente que demora >45s vira `Round1Failure(reason="timeout")`. `Round1Failure.reason` Literal aceita `"timeout"`.
- [ ] `Round2Runner.run(..., deadline_s=25)` aplica timeout por chamada individual.
- [ ] `Round3Runner.run(..., deadline_s=25)` mesmo.
- [ ] Em R2/R3, timeout em um agente **não interrompe** os outros — apenas o agente lento vira failure, próximo agente continua.
- [ ] **Sem retry** após timeout — agente é chamado uma única vez.

**Formatter timeout:**

- [ ] `DebateFormatter.format(verdict, deadline_s=10)`: LLM call que demora >10s cai no fallback determinístico (mesmo caminho de exceção genérica). Log WARNING menciona `"timeout"`.

**Global deadline:**

- [ ] `DebateOrchestrator.run_decision_with_timeout(debate_id)`:
  - Sem exceder 150s → retorna `DebateGraphState` normal.
  - Excedendo 150s → raise `TimeBudgetExceededError(elapsed_s=..., deadline_s=150.0, last_node=...)` E marca `debate.status = abandoned` na DB.
- [ ] Caller recebe a exception; UI/bot handler (futura feature) traduz para mensagem de "tempo esgotado" ao usuário.

**Persistência em timeout global:**

- [ ] `debate_session.status` é atualizado para `abandoned` antes da exception ser raised — verificável via `repository.load(debate_id).status` no caller.
- [ ] Mensagens parciais (R1 já produzido, R2 incompleto, etc.) **permanecem persistidas** — não há rollback. Justificativa: auditoria de "o que tinha quando estourou".

**Background thread cleanup:**

- [ ] Em timeout global, `ThreadPoolExecutor.shutdown(wait=False)` é chamado — `run_decision_with_timeout` não bloqueia esperando.
- [ ] Documentar em `notes.md`: thread pode continuar e gravar `r1/r2/r3_messages` posteriormente; consumidores (juiz, formatter) que rodam dentro do thread podem completar e marcar `completed`. Caller ignorou o resultado mas os dados ficam no DB.

**Sem retry:**

- [ ] Nenhum nó/runner faz retry após timeout (nem após exceção). Verificável: fake agent que dorme 0.5s com `deadline_s=0.1` é chamado **uma única vez**.

**Testes (LLM mockado, agentes via FakeAgent):**

- [ ] `test_settings_loaded_from_env` — set env var, instanciar Settings, ler valor.
- [ ] `test_get_default_timeouts_uses_settings`.
- [ ] `test_round_1_timeout_becomes_failure` — fake agent dorme 1s; `deadline_s=0.2`; result tem failure(reason="timeout").
- [ ] `test_round_1_timeout_does_not_retry` — fake `calls == 1`.
- [ ] `test_round_2_timeout_does_not_block_next_agent`.
- [ ] `test_round_3_timeout_does_not_block_next_agent`.
- [ ] `test_formatter_timeout_falls_back` — LLM mock dorme 1s; `deadline_s=0.1`; resultado é fallback string.
- [ ] `test_orchestrator_completes_within_deadline` — happy path simulado em <1s real.
- [ ] `test_orchestrator_times_out_and_marks_abandoned`:
  - `DebateOrchestrator` com agents fakes que dormem 2s e `global_deadline_s=0.5`.
  - `pytest.raises(TimeBudgetExceededError)`.
  - `repository.load(debate_id).status == DebateStatus.abandoned`.
- [ ] `test_orchestrator_preserves_partial_messages_after_timeout` — r1 já gravado quando timeout estourar em r2.
- [ ] LLM **nunca** chamado de verdade.

**Ruff/format:**

- [ ] Sem regressão. Imports limpos.

---

## Fora do Escopo

- R1/R2/R3 runners — features 58/59/60 (esta feature **passa** `deadline_s` para eles).
- Juiz determinístico — feature 63 (puro Python, sem timeout próprio).
- Formatter LLM — feature 64 (esta feature wrappa em timeout).
- LangGraph graph — feature 62 (esta feature wrappa o graph invoke).
- Tool `evaluate_purchase` — feature 38.
- Mensagem amigável ao usuário em timeout — handler do bot (futura feature de wiring).
- Cancelar threads no timeout (Python não suporta cancelamento cooperativo sem reescrita do código para asyncio); aceito que threads de background possam continuar.
- Reduzir custos via early stopping (matar agente lento e seguir com 2/3) — **isso já está implementado** indiretamente: timeout vira failure no runner, juiz roda com 2/3 (consistência com §6.4.6).
- Métricas de elapsed por nó — fora do MVP. `polaris stats` (feature 67) pode agregar `llm_usage.latency_ms` se virar requisito.
- Suporte a deadline dinâmico (recomputar `deadline_s` baseado em quanto já passou) — MVP usa valores fixos por chamada; calibrar se virar problema.
