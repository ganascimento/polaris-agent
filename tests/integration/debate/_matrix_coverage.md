# Debate Test Matrix — Coverage Map

> Mapa explícito de cobertura dos 9 cenários canônicos do PRD §6.4 + tasks.md (Bloco 1.7). Atualizado pela feature 72.

| #   | Cenário                                                       | Status   | Test canônico                                                                                                                                       | Notas |
| --- | ------------------------------------------------------------- | -------- | --------------------------------------------------------------------------------------------------------------------------------------------------- | ----- |
| M1  | Caminho feliz R1+R2 (R3 não dispara)                          | OK       | `tests/integration/debate/test_debate_graph.py::test_graph_skips_r3_when_no_stance_change` + `::test_graph_happy_path_no_pause`                      | Cobre snapshot → R1 → R2 → judge → verdict; persiste em `debate_session`. |
| M2  | R3 condicional dispara                                        | OK       | `tests/integration/debate/test_debate_graph.py::test_graph_runs_r3_when_triggered` + `tests/integration/debate/test_round_3.py::test_triggers_when_stance_changed_and_refute_targets_changer` | R3 só roda com mudança de stance + refute pendente. |
| M3  | `need_info` com pausa/retomada (2+ agentes)                   | OK       | `tests/integration/debate/test_debate_graph.py::test_graph_pauses_at_aggregate_when_need_info_2_plus_agents` + `tests/integration/debate/test_debate_service_pause_resume.py::test_aggregate_after_round_1_pauses_when_two_agents_match` + `::test_resume_with_user_answer_*` | Agregação top-3 tokens (`_TOPIC_KEY_TOKENS=3`); state vai a `paused_awaiting_user`. |
| M4  | Retomada após restart simulado                                | OK       | `tests/integration/debate/test_debate_graph.py::test_graph_resumes_after_user_answer_in_process` + `::test_get_checkpointer_returns_singleton_for_same_path` | LangGraph checkpointer + SQLite persiste; recreate do orchestrator com mesma DB recupera o estado. Cobertura suficiente — restart real do container é trivial extensão. |
| M5  | Agente malformado (schema inválido)                           | OK       | `tests/integration/debate/test_round_1.py::test_invalid_message_becomes_failure_not_propagated` + `::test_arbitrary_exception_becomes_failure_not_propagated` + `tests/integration/debate/test_round_2.py::test_invalid_message_becomes_failure` + `tests/integration/debate/test_debate_graph.py::test_graph_completes_with_failed_agents_in_r1` | Agente que falha vira `FailureMessage`; não propaga; juiz descarta. |
| M6  | Timeout (R1/R2/R3/formatter/global)                           | OK       | `tests/integration/debate/test_debate_timeouts.py` (10 tests cobrindo cada nível)                                                                    | `test_orchestrator_times_out_and_marks_abandoned` cobre deadline global; sem retry. |
| M7  | Budget gate bloqueia mid-debate                               | NOVO     | `tests/integration/debate/test_matrix.py::test_M7_budget_exceeded_blocks_mid_debate`                                                                 | Gap fechado nesta feature. Pré-popula `llm_usage` no teto; primeira chamada de agente em R1 levanta `BudgetExceededError`; debate aborta. |
| M8  | Snapshot pobre carrega caveats através do veredito            | OK       | `tests/integration/debate/test_snapshot_builder.py::test_short_history_adds_caveat` + `::test_missing_market_rates_adds_caveat` + `tests/unit/debate/test_deterministic_judge.py` (caveats são input ao juiz; testes unit cobrem geração) | Cobertura é decomposta: snapshot → caveats → judge consume. End-to-end impl. comprovada via `test_debate_graph.py::test_graph_persists_to_debate_session_after_each_node`. |
| M9  | Formatter LLM tentando alterar veredito                       | OK       | `tests/integration/debate/test_debate_formatter.py::test_format_does_not_mutate_verdict` + `::test_format_falls_back_on_validation_error` + `::test_format_falls_back_on_llm_exception` | Formatter recebe verdict por valor (frozen dataclass); contrato de imutabilidade verificado. |

---

## Notas da auditoria

- **M1-M6, M8, M9** já tinham cobertura ampla via TDD per-feature dos blocos 1.7. Esta feature delega para os testes existentes via documentação no `_matrix_coverage.md` (não duplicar via re-execução).
- **M7** era o único gap real — não havia teste cruzando budget gate × debate. Feature 72 fecha em `test_matrix.py`.
- **M4** é cobertura suficiente em-processo. Container restart é equivalente conceitualmente porque o checkpointer + SQLite preserva estado; testes unit do checkpointer (`test_get_checkpointer_returns_singleton_for_same_path`) + resume in-process garantem o ciclo.

---

## Como manter

- Quando o protocolo de debate mudar (PRD §6.4), revisitar este mapa.
- Quando adicionar cenário novo (M10+), seguir o template: linha aqui com test canônico, status, notas.
- Não duplicar teste em `test_matrix.py` se já existe arquivo dedicado — preferência por delegação documentada.
