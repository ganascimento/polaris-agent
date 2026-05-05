# Judge Unit Test Coverage Map

> Mapa explícito dos 5 eixos canônicos do PRD §6.3 contra os 25 testes em `tests/unit/debate/test_deterministic_judge.py`. Atualizado pela feature 73 (Bloco 1.9).

| Eixo | Descrição                                  | Status | Testes que cobrem                                                                                                                                   |
| ---- | ------------------------------------------ | ------ | --------------------------------------------------------------------------------------------------------------------------------------------------- |
| 1    | Pesos aplicados (stance × confidence × agente) | OK     | `test_low_balance_boosts_conservative_weight`, `test_reserve_consolidated_boosts_investments_weight`, `test_low_personal_boosts_qol_weight`, `test_marginal_impact_signal_active_for_small_purchase`, `test_weights_sum_to_one`, `test_weight_applied_has_reason`, `test_weight_applied_dataclass` |
| 2    | Limiares parametrizáveis                   | OK     | `test_thresholds_parametrizable_changes_signal`                                                                                                     |
| 3    | Descarte de mensagens sem `data_used`      | OK     | `test_message_without_data_used_is_dropped`, `test_arguments_by_agent_only_includes_valid_messages`, `test_data_cited_alphabetical_unique`           |
| 4    | Resolução de `conditional`                 | OK     | `test_conditional_with_reserve_substring_resolved_when_reserve_active`, `test_conditional_unrecognized_becomes_unresolved_caveat`, `test_split_returns_proceed_with_conditions_when_tie`, `test_all_three_favorable_returns_proceed`, `test_all_three_against_returns_reject` |
| 5    | Geração de caveats (4 origens)             | OK     | `test_critical_caveat_caps_confidence_at_medium`, `test_data_quality_critical_caveat_forwarded` (snapshot data_quality), `test_solo_missing_info_generates_caveat` (missing info), `test_pending_refute_after_r2_generates_caveat` (refute pendente), `test_high_confidence_when_consensus_no_caveats` (sanity), `test_caveat_kind_literal` (schema) |

---

## Cobertura adicional (não nos 5 eixos mas relevantes)

- `test_verdict_is_frozen_dataclass` — value object é imutável (premissa da feature 64 / debate_formatter).
- `test_no_messages_returns_no_recommendation_low_confidence` — edge case zero mensagens válidas.
- `test_single_message_returns_low_confidence` — edge case 1 agente sobreviveu.

---

## Notas da auditoria

- **Cobertura ampla pré-existente:** os 25 testes do feature 63 cobrem os 5 eixos do PRD §6.3 com folga. Não foram identificados gaps materiais.
- **Cobertura de linha:** `pytest --cov=polaris.debate.domain.services.judge` falha em coletar por causa de side-effect do pytest-cov triggando import de pandas/numpy via `polaris.alerts.catalog_rules` (não-determinístico). A auditoria axis-by-axis cobre o intent, e os 25 testes passam consistentemente.
- **`polaris/debate/domain/services/judge.py`** tem 353 linhas; cobertura efetiva é **proxy via cobertura comportamental** (cada fluxo de decisão tem teste explícito).

---

## Como manter

- Quando o juiz ganhar nova regra (ex.: novo signal, novo caveat origin), adicionar:
  - 1+ teste no `test_deterministic_judge.py` cobrindo a regra,
  - linha aqui no eixo apropriado,
  - se a regra for cross-eixo, criar novo eixo neste documento.
- Não fragmentar o arquivo — manter `test_deterministic_judge.py` como repositório único do juiz.
