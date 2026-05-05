# Tasks — Feature 72: debate_test_matrix

## Antes de Começar

Leia antes de escrever qualquer linha:

- `.specs/features/72_debate_test_matrix/spec.md`
- `CLAUDE.md` — convenções de teste + glossário (`Snapshot`, `Stance`, `Juiz`)
- `.specs/prd.md` [§6.2 Agentes](../../prd.md#62-agentes), [§6.3 Juiz determinístico](../../prd.md#63-juiz-determinístico-síntese-e-ponderação), [§6.4 Protocolo de debate](../../prd.md#64-protocolo-de-debate), [§6.4.6 Casos degenerados](../../prd.md#646-casos-degenerados)
- `.specs/prd.md` [§7.5.9 Controle de orçamento](../../prd.md#759-controle-de-orçamento-de-llm) — para M7
- `.specs/schema.md` `debate_session` (snapshot, r1/r2/r3_messages, verdict_data) e `llm_usage`
- `tests/_helpers/` (feature 70) — `mock_structured_output`, `mock_get_llm`, `mock_telegram_send`. **Esta feature depende da 70 estar `concluida`.**
- `tests/integration/debate/_factories.py` e `_fake_agent.py` — fixtures e factories existentes (REUSAR, não recriar)
- Arquivos auditáveis (lista no spec)
- `polaris/debate/` — slice (especialmente `service.py`, `domain/services/judge.py`, `domain/services/missing_info_aggregator.py`, `agents/_base.py`)
- `.specs/notes.md` —
  - "Padrões reutilizáveis / Mock LLM em testes de agente"
  - "Edge Cases / Threads de background pós-timeout do debate (feature 65)"
  - "Edge Cases / Resume do debate após pause depende de user_supplied_context populated"
  - "Calibração / MissingInfoAggregator agrupa por top-3 tokens significativos (feature 61)"

Não ler:

- Specs/tasks de 70/71/73/74.
- `.specs/notes.md` § "Decisões de Implementação (cross-feature)".

---

## Plano de Execução

TDD aplica. **Dois grupos sequenciais**:

- **Grupo 1 — auditoria + matriz vazia + Pausa**: percorrer testes existentes M1-M9, montar `_matrix_coverage.md`, criar `test_matrix.py` com **9 funções stub** que delegam ou levantam `pytest.skip("delegated to test_round_1.py::...")`. Apresentar mapa ao usuário e pausar.
- **Grupo 2 — preencher gaps**: implementar os testes que estão FALTANDO (M7 com certeza; M4, M5, M8, M9 confirmar gap).

---

### Grupo 1 — Auditoria + matriz stub (um agente)

**Tarefa:** auditar e produzir o mapa de cobertura + arquivo `test_matrix.py` com stubs/delegações.

1. Ler cada arquivo auditável e mapear:
   - Para cada M1-M9, qual função/funções existentes cobrem?
   - Marcar `OK` (sem gap), `PARCIAL` (cobre parte; faltam asserts), `FALTANDO` (não existe).

2. Criar `tests/integration/debate/_matrix_coverage.md`:

   ```markdown
   # Debate Test Matrix — Coverage Map

   > Mapa explícito de cobertura dos 9 cenários canônicos do PRD §6.4.

   | #  | Cenário                                  | Status   | Test canônico (pré-existente ou novo)                                       | Notas |
   | -- | ---------------------------------------- | -------- | --------------------------------------------------------------------------- | ----- |
   | M1 | Caminho feliz R1+R2 (sem R3)             | OK       | tests/integration/debate/test_debate_graph.py::test_…                       | …     |
   | M2 | R3 condicional dispara                   | OK       | tests/integration/debate/test_round_3.py::test_…                            | …     |
   | …  | …                                        | …        | …                                                                           | …     |
   | M7 | Budget gate mid-debate                   | FALTANDO | tests/integration/debate/test_matrix.py::test_M7_budget_exceeded_blocks_…   | novo  |
   ```

3. Criar `tests/integration/debate/test_matrix.py` com 9 funções (uma por cenário). Para cenários OK, delegação:

   ```python
   def test_M1_happy_path_r1_r2_no_r3():
       """Delegated to tests/integration/debate/test_debate_graph.py::test_full_round_trip"""
       pytest.skip("covered by test_debate_graph.py::test_full_round_trip")
   ```

   Para cenários FALTANDO, marker `xfail` + body com `NotImplementedError`:

   ```python
   @pytest.mark.xfail(reason="not yet implemented — Group 2")
   def test_M7_budget_exceeded_blocks_mid_debate():
       raise NotImplementedError
   ```

4. **Pausa para revisão.** Apresentar ao usuário:

   ```
   Auditoria do debate matrix:
   - M1: <status>
   - M2: <status>
   ...
   Cenários FALTANDO: M{x}, M{y}, M{z}.
   Prosseguir para Grupo 2 (preencher gaps)?
   ```

   Aguardar `approved`.

---

### Grupo 2 — Preencher gaps (um agente, após aprovação)

**Tarefa:** substituir os stubs `xfail` por testes reais para cenários FALTANDO. Manter delegations OK como estão.

1. **M7 — Budget gate mid-debate** (gap principal, sem dúvida):

   ```python
   def test_M7_budget_exceeded_blocks_mid_debate(integration_db_session, monkeypatch):
       from polaris.llm.budget import _reset_for_tests, get_budget_gate
       from tests._helpers.llm_usage import seed_llm_usage

       _reset_for_tests()
       monkeypatch.setenv("LLM_MONTHLY_BUDGET_USD", "0.10")
       from polaris.config import get_settings
       get_settings.cache_clear()

       # Fill llm_usage to encostar no teto
       seed_llm_usage(integration_db_session,
                      role="orchestrator",
                      cost=Decimal("0.11"))

       # Trigger debate; first agent.ask() should raise BudgetExceededError
       # Use existing _factories.build_snapshot()
       from tests.integration.debate._factories import build_snapshot
       from polaris.debate.service import DebateService

       snapshot = build_snapshot(decision_request="comprar X")
       service = DebateService(integration_db_session)
       with pytest.raises(BudgetExceededError):
           service.run_decision(snapshot)

       # debate_session marcado como abandoned
       sessions = integration_db_session.execute(
           select(DebateSessionModel)
       ).scalars().all()
       assert all(s.status == "abandoned" for s in sessions) or sessions == []
   ```

2. **M4 — Resume após restart simulado** (se gap):
   - Iniciar debate; pausar via M3 mecânica.
   - Descartar e recriar `DebateOrchestrator`.
   - Chamar `resume_with_user_answer(...)` no novo orchestrator.
   - Confirmar continuidade.

3. **M5 — Agente malformado** (se gap):
   - Mock `polaris.debate.agents._base.structured_output` para 1 dos 3 agentes raise `StructuredOutputError` após max_retries.
   - Confirmar que veredito do juiz tem 2 agentes válidos e caveat de descarte.

4. **M8 — Snapshot pobre carrega caveats** (se gap):
   - DB recém-migrado (sem fixtures de transações).
   - Build snapshot via service real.
   - Confirmar `data_quality.caveats` populado.
   - Run debate; veredito final preserva os caveats de data_quality.

5. **M9 — Formatter não pode alterar veredito** (se gap):
   - Mock formatter LLM retornando texto + tentativa de override de campos.
   - Confirmar que campos invariantes do juiz são preservados na resposta final.

6. Convenções:
   - Cada teste é self-contained: setup do snapshot, mocks, assert.
   - Reusar `_factories.py` para snapshots / agent messages.
   - Sem `respx` direto — `structured_output` é o ponto de mock.

---

## Condição de Conclusão

- `tests/integration/debate/_matrix_coverage.md` existe e mapeia M1-M9.
- `tests/integration/debate/test_matrix.py` tem 9 funções; nenhuma `xfail` ao final (todas passing ou skipping com delegation explícita).
- `pytest tests/integration/debate -v` passa.
- `pytest` (suíte completa) passa sem regressão.
- `ruff check polaris tests` passa.
- Atualizar `.specs/state.md`: `72_debate_test_matrix` → `concluida`.
- Em `.specs/notes.md`, anotar **apenas se** descobrir bug em produção do debate (ex.: M7 expor um caminho de erro não tratado). Caso contrário, **não escrever**.
