# Tasks — Feature 63: deterministic_judge

## Antes de Começar

Ler antes de escrever qualquer código:

- `CLAUDE.md` — convenções gerais; especificamente "Domain — entidades puras" (juiz é domain service).
- `.specs/features/63_deterministic_judge/spec.md` — contrato e critérios.
- `.specs/prd.md` §6.3 (632–674 — função objetiva, regras de ponderação, limiares iniciais), §6.4.1 (705–745 — `data_used` obrigatório), §6.4.7 (810–851 — entrega ao juiz).
- `polaris/debate/domain/agent_message.py` — `AgentMessage`, `Stance`, `Confidence`, `AgentName`, `RespondsToRef`, `ResponseType.refute`.
- `polaris/debate/domain/snapshot.py` — `Snapshot`, `CashflowProjection`, `EmergencyReserve`, `SpendingPatterns`, `DataQuality`, `DataQualityCaveat`.
- `polaris/debate/domain/services/missing_info_aggregator.py` — `AggregatedQuestion` (consumido como input para gerar `solo_missing_info` caveats).
- `tests/integration/debate/_factories.py` — `make_snapshot` (e helpers para testes).
- `.specs/notes.md` "Padrões reutilizáveis" — Decimal para valores monetários (não float).

---

## Plano de Execução

2 grupos. **TDD aplica** — juiz é função pura unit-testável.

- **Grupo 1 (sequencial):** testes unit completos do juiz. **Pausa para aprovação.**
- **Grupo 2 (sequencial após 1):** implementação do juiz + dataclasses + helpers de sinal.

**Dependências:** features 53, 54, 61 todas `concluida`.

---

### Grupo 1 — Testes (one agent)

**Tarefa:** Escrever testes unit antes da implementação.

1. Criar `tests/unit/debate/test_deterministic_judge.py`:
   - Helpers locais:
     - `_msg(agent, *, round=1, stance, confidence=Confidence.medium, key_arguments=("a",), data_used=("current_balance",), responds_to=(), conditions=())` — constrói `AgentMessage`.
     - `_snapshot_with_low_balance()`, `_snapshot_with_reserve_3plus_months()`, etc. — usar `make_snapshot` e overrides.

2. Cobertura conforme `spec.md`:
   - Schema do verdict (3 testes).
   - Filtro `data_used` vazio (2 testes).
   - Sinais e pesos (5 testes — um por sinal + soma=1).
   - Resolução conditional (3 testes).
   - Recomendação (5 testes — todos favorable, todos against, tie, conditional resolved, conditional unresolved).
   - Confidence (4 testes — low por 0/1 mensagem, high com peso, medium com caveat crítico).
   - Caveats (5 testes — um por kind).
   - `JudgeThresholds` parametrizado (1 teste).

3. Padrão dos asserts: comparar dataclasses por igualdade quando possível; para `tuple[Caveat, ...]`, asserts com `any(c.kind == X and "substring" in c.detail for c in v.caveats)`.

4. Rodar `.venv/bin/pytest tests/unit/debate/test_deterministic_judge.py -v` → **vermelho**.

**Convenções obrigatórias:**

- Sem DB, sem LLM (puramente domain).
- `Decimal` para monetários, nunca `float`.
- Testes em inglês.

**Pausa para aprovação.**

---

### Grupo 2 — DeterministicJudge implementation (one agent, sequencial após 1)

**Tarefa:** Implementar o juiz puro.

1. Criar `polaris/debate/domain/services/judge.py`:
   - Dataclasses (frozen): `JudgeThresholds`, `WeightApplied`, `Caveat`, `Verdict` conforme spec.
   - Enum `Recommendation(StrEnum)` com 4 valores.
   - Helpers de sinal:
     ```python
     def _avg_fixed_outflows_3m(snapshot: Snapshot) -> Decimal:
         months = snapshot.cashflow_projection.months[:3]
         if not months:
             return Decimal("0")
         total = sum((m.fixed_outflows for m in months), Decimal("0"))
         return total / Decimal(len(months))

     def _signal_low_balance(snapshot, t: JudgeThresholds) -> bool: ...
     def _signal_reserve_consolidated(snapshot, t) -> bool: ...
     def _signal_low_personal(snapshot, t) -> bool: ...
     def _signal_marginal_impact(snapshot, t) -> bool: ...
     ```
   - `class DeterministicJudge`:
     - `__init__(self, thresholds: JudgeThresholds | None = None)`.
     - `synthesize(...)` conforme algoritmo do spec.
     - Helper `_resolve_conditional(condition: str, snapshot, signals) -> Literal["resolved_proceed", "unresolved"]` — heurística MVP: se `"reserve"` substring + `signals.reserve_consolidated` → resolved; senão unresolved.
     - Helper `_compute_weights(messages, signals, thresholds) -> tuple[WeightApplied, ...]` — implementa boost de 0.2 por sinal ativo + base 0.33 + normalização.
     - Helper `_pick_recommendation(weighted_stances, has_unresolved) -> Recommendation`.
     - Helper `_compute_confidence(n_valid, weighted_winner, has_critical_caveats, threshold) -> Confidence`.
     - Helper `_collect_caveats(snapshot, dropped_messages, solo_missing_info, conditional_states, r2_messages, r3_messages) -> tuple[Caveat, ...]`.
     - Helper `_pending_refute_check(r1, r2, r3) -> bool` — detecta se há `responds_to.refute` em r2 apontando agente que mudou stance E `r3 == ()`.

2. Modificar `polaris/debate/__init__.py` — re-exportar:
   - `DeterministicJudge`, `JudgeThresholds`, `Verdict`, `Recommendation`, `WeightApplied`, `Caveat`.

3. Rodar `.venv/bin/pytest tests/unit/debate/test_deterministic_judge.py -v` → **verde**.
4. Rodar `.venv/bin/pytest -q` (suite completa) — sem regressão.
5. Rodar `.venv/bin/ruff check polaris tests` + `ruff format`.

**Convenções obrigatórias:**

- `Decimal` em todo cálculo monetário.
- Domain service: pure Python, zero ORM, zero `Session`, zero LLM.
- Sem comentários óbvios; rationale tem que ser inglês ASCII.
- `synthesize` é função pura: mesmo input produz mesmo output.

---

## Condição de Conclusão

- Todos os critérios em `spec.md` satisfeitos.
- `.venv/bin/pytest tests/unit/debate -v` passa.
- `.venv/bin/pytest -q` passa.
- `.venv/bin/ruff check polaris tests migrations` passa.
- Atualizar `.specs/state.md`: feature 63 → `concluida`.
