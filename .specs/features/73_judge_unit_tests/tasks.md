# Tasks — Feature 73: judge_unit_tests

## Antes de Começar

Leia antes de escrever qualquer linha:

- `.specs/features/73_judge_unit_tests/spec.md`
- `CLAUDE.md` — convenções de teste (unit puro)
- `.specs/prd.md` [§6.3 Juiz determinístico](../../prd.md#63-juiz-determinístico-síntese-e-ponderação) (linhas 632-674)
- `.specs/prd.md` [§6.4.1 Mensagem estruturada](../../prd.md#641-mensagem-estruturada-json-com-schema) (linhas 705-745)
- `polaris/debate/domain/services/judge.py` (módulo a cobrir 100%)
- `polaris/debate/domain/verdict.py` (value object)
- `polaris/debate/domain/agent_message.py` (entrada do juiz)
- `polaris/debate/domain/stance.py` (enum + transições)
- `tests/unit/debate/test_deterministic_judge.py` (25 testes existentes — auditar antes de duplicar)

Não ler:

- Specs/tasks de 70/71/72/74.

---

## Plano de Execução

TDD aplica de forma trivial — testes **são** o entregável. **Dois grupos sequenciais**:

- **Grupo 1 — auditoria** (sequencial primeiro): mapear os 25 testes existentes contra os 5 eixos canônicos; produzir `_judge_coverage.md`. **Pausa para revisão** se houver eixo FALTANDO.
- **Grupo 2 — preencher gaps** (após aprovação): adicionar testes ao mesmo `test_deterministic_judge.py`. Verificar cobertura 100% via `pytest-cov`.

---

### Grupo 1 — Auditoria + mapa (um agente)

**Tarefa:** auditar e mapear cobertura dos 25 testes existentes contra os 5 eixos.

1. Ler `tests/unit/debate/test_deterministic_judge.py` (todos os 25 testes) e `polaris/debate/domain/services/judge.py`.

2. Para cada teste existente, determinar qual(is) eixo(s) cobre.

3. Para cada eixo (1-5), determinar se está coberto por `OK`, `PARCIAL` (cobre parte), ou `FALTANDO`.

4. Criar `tests/unit/debate/_judge_coverage.md`:

   ```markdown
   # Judge Unit Test Coverage Map

   > Mapa explícito dos 5 eixos canônicos do PRD §6.3 contra os testes em test_deterministic_judge.py.

   | Eixo | Descrição                                  | Status   | Testes que cobrem                                         |
   | ---- | ------------------------------------------ | -------- | --------------------------------------------------------- |
   | 1    | Pesos aplicados (stance × confidence)      | OK       | test_weights_*, test_three_agents_*                        |
   | 2    | Limiares parametrizáveis                   | …        | …                                                         |
   | 3    | Descarte sem data_used                     | …        | …                                                         |
   | 4    | Resolução de conditional                   | …        | …                                                         |
   | 5    | Geração de caveats (4 origens)             | …        | …                                                         |
   ```

5. Rodar `pytest --cov=polaris.debate.domain.services.judge tests/unit/debate/test_deterministic_judge.py --cov-report=term-missing` para descobrir linhas não cobertas. Anexar lista ao mapa.

6. **Pausa para revisão.** Apresentar:

   ```
   Coverage atual do juiz:
   - Eixo 1 (pesos): OK
   - Eixo 2 (limiares): PARCIAL — falta caso de borda em threshold exato
   - Eixo 3 (descarte): FALTANDO
   - Eixo 4 (conditional): OK
   - Eixo 5 (caveats): PARCIAL — falta origem timeout
   - Cobertura linha: 87% (linhas 42-45, 88-92 não cobertas)

   Prosseguir para Grupo 2 (gaps + 100% line coverage)?
   ```

   Aguardar `approved`.

---

### Grupo 2 — Preencher gaps (um agente, após aprovação)

**Tarefa:** adicionar testes ao `test_deterministic_judge.py` até cobertura completa.

1. Para cada eixo `PARCIAL` ou `FALTANDO`, escrever teste(s) novo(s) no mesmo arquivo:

   - **Eixo 2 — limiares parametrizáveis**:
     - `test_threshold_boundary_inclusive_or_exclusive`: input com soma exatamente no threshold; assert recommendation conforme convenção do código (`>=` ou `>`).
     - `test_custom_threshold_changes_recommendation`: se o juiz aceitar threshold via construtor, fornecer 2 thresholds diferentes e o mesmo input; assert outputs diferentes.

   - **Eixo 3 — descarte sem `data_used`**:
     - `test_judge_drops_message_without_data_used`: 3 mensagens, 1 com `data_used=[]`. Assert agente descartado não pesa, recommendation reflete os 2 restantes, caveats contém entrada explícita.

   - **Eixo 4 — resolução de conditional**:
     - `test_conditional_majority_unifies_conditions`: 2 agentes `conditional` com conditions `["X", "Y"]` e `["Y", "Z"]`. Assert verdict.conditions = `["X", "Y", "Z"]` (set merge, ordem estável).
     - `test_one_conditional_two_others_recommendation_follows_weight`: 1 conditional + 2 favorable. Assert recommendation = favorable; caveat menciona conditional minority.

   - **Eixo 5 — caveats (4 origens)**:
     - `test_caveats_include_data_quality_from_snapshot`: input snapshot com `data_quality.caveats=["months_of_history < 3"]`. Assert verdict.caveats inclui a entrada.
     - `test_caveats_include_timeout_dropped_agent`: agente marcado com `dropped_reason="timeout"`. Assert caveat menciona timeout.
     - `test_caveats_include_unanswered_need_info`: agente em `need_info` não respondido. Assert caveat.
     - `test_caveats_no_dedup_collisions`: múltiplos caveats de origens distintas; assert lista preservada.

2. Após cada teste, rodar `pytest tests/unit/debate/test_deterministic_judge.py -v`.

3. Quando todos passarem, rodar `pytest --cov=polaris.debate.domain.services.judge tests/unit/debate/test_deterministic_judge.py --cov-report=term-missing` e confirmar **100%** das linhas.

4. Se cobertura ficar abaixo de 100% por **branch morto** (código alcançável só por estado impossível), documentar no `_judge_coverage.md` em uma seção `Branches não cobertos (dead code)` justificando.

5. Convenções:
   - Testes 100% unit (sem DB, sem LLM, sem session, sem `respx`).
   - Construir `AgentMessage` via factory leve (não usar `_factories.py` da integration; criar localmente se preciso).
   - `Verdict` é o output a inspecionar.
   - Pydantic v2 para schemas (já é o caso).

---

## Condição de Conclusão

- Todos os critérios de aceitação do `spec.md` satisfeitos.
- `tests/unit/debate/_judge_coverage.md` existe e mostra OK em todos os 5 eixos.
- `pytest --cov=polaris.debate.domain.services.judge tests/unit/debate/test_deterministic_judge.py` reporta 100% de cobertura de linha.
- `pytest` (suíte completa) passa sem regressão.
- `ruff check polaris tests` passa.
- Atualizar `.specs/state.md`: `73_judge_unit_tests` → `concluida`.
- Em `.specs/notes.md`, anotar **apenas se** descobrir bug ou inconsistência no juiz durante a auditoria. Caso contrário, **não escrever**.
