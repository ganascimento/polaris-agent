# Feature 63 — deterministic_judge

## Objetivo

Implementar o **juiz determinístico** ([PRD §6.3](../../prd.md#63-juiz-determinístico-síntese-e-ponderação)): função pura (sem LLM, sem I/O) que recebe `r1_messages`, `r2_messages`, `r3_messages` (todas `tuple[AgentMessage, ...]`) e o `Snapshot`, e produz um **veredito estruturado** auditável `{ recommendation, confidence, rationale, arguments_by_agent, data_cited, weights_applied, caveats }`.

Aplicação das regras de [§6.3](../../prd.md#63-juiz-determinístico-síntese-e-ponderação):

1. **Descarte de mensagens sem `data_used`** — guard contra overconfidence.
2. **Pesos contextuais** por sinal observado nos dados (4 sinais com limiares parametrizáveis).
3. **Resolução de `conditional`** — se a condição é verificável pelo snapshot, juiz resolve para `proceed` ou `reject`; senão registra como caveat.
4. **Geração de caveats** — para `data_quality.caveats` críticos, agentes que falharam (mensagem ausente em alguma rodada), `solo_requests` da feature 61 (1 agente perguntou solo), R3 não disparado mas com refute pendente em R2.

Limiares **parametrizáveis** via dataclass `JudgeThresholds` injetada no construtor (defaults conforme §6.3 tabela). Esta feature **destrava** features 64 (formatter consome veredito) e 38 (`evaluate_purchase` que retorna o veredito).

---

## Referência nos Specs

- prd.md: §6.1 (581–588 — princípios), §6.3 (632–674 — função objetiva, regras de ponderação, limiares iniciais), §6.4.1 (705–745 — schema da mensagem; `data_used` obrigatório), §6.4.4 (777–784 — critério de parada), §6.4.7 (810–851 — entrega ao juiz)
- schema.md: nada novo. Veredito não é persistido em coluna própria no MVP — fica em memória, vai pro formatter, e o `debate_session` registra apenas as mensagens R1/R2/R3 + status `completed`. Decisão registrada em `notes.md` futuras se houver requisito de auditoria por chat.
- tools.md: tool `get_recent_decisions` (feature 38) consumirá o veredito persistido via formatter; esta feature não persiste.
- use_cases.md: §6 ("Juiz determinístico com limiares parametrizáveis (sem 4º agente LLM decisor)", "Casos degenerados — agente malformado")

---

## Arquivos Envolvidos

**Criar:**

- `polaris/debate/domain/services/judge.py`:
  - `class Recommendation(StrEnum)`:
    - `proceed = "proceed"`
    - `reject = "reject"`
    - `proceed_with_conditions = "proceed_with_conditions"`
    - `no_recommendation = "no_recommendation"` — todos descartados / R1 vazia.
  - `@dataclass(frozen=True) class WeightApplied`:
    - `agent: AgentName`
    - `weight: Decimal`
    - `reason: str` (e.g., `"saldo_projetado_baixo"`, `"reserva_consolidada"`, `"baixa_freq_pessoal"`, `"impacto_marginal"`, `"baseline"`).
  - `@dataclass(frozen=True) class Caveat`:
    - `kind: Literal["data_quality", "agent_failure", "solo_missing_info", "unresolved_conditional", "pending_refute_after_r2"]`
    - `detail: str`.
  - `@dataclass(frozen=True) class Verdict`:
    - `recommendation: Recommendation`
    - `confidence: Confidence` (low / medium / high — reusa enum de `agent_message`)
    - `rationale: str` — texto curto em **inglês** (formatter LLM traduz/formata)
    - `arguments_by_agent: dict[AgentName, tuple[str, ...]]` — key_arguments agregados por agente
    - `data_cited: tuple[str, ...]` — união ordenada de `data_used` de todas as mensagens válidas
    - `weights_applied: tuple[WeightApplied, ...]`
    - `caveats: tuple[Caveat, ...]`
  - `@dataclass(frozen=True) class JudgeThresholds`:
    - `low_balance_pct_of_avg_fixed: Decimal = Decimal("0.20")` — saldo projetado < 20% do gasto fixo médio
    - `low_balance_absolute: Decimal = Decimal("500")` — ou < R$ 500 absoluto, o que for maior
    - `reserve_consolidated_months: int = 3` — reserva ≥ 3 meses
    - `low_personal_count_in_30d: int = 1` — < 1 transação em `leisure_and_personal` em 30 dias
    - `marginal_impact_pct_of_avg_fixed: Decimal = Decimal("0.05")` — < 5% gasto fixo médio
    - `confidence_high_threshold_total_weight: Decimal = Decimal("0.6")` — peso agregado >= esse → confidence high
    - `confidence_low_threshold_message_count: int = 1` — apenas 1 mensagem válida → confidence low
  - `class DeterministicJudge`:
    - `__init__(self, thresholds: JudgeThresholds | None = None)` — usa defaults se `None`.
    - `def synthesize(self, *, snapshot: Snapshot, r1_messages: tuple[AgentMessage, ...], r2_messages: tuple[AgentMessage, ...] = (), r3_messages: tuple[AgentMessage, ...] = (), solo_missing_info: tuple[AggregatedQuestion, ...] = ()) -> Verdict`:
      1. **Concatenar todas as mensagens** das 3 rodadas em ordem cronológica.
      2. **Filtrar** as que têm `data_used` não-vazio. As descartadas viram caveat `agent_failure` (uma por agente faltante por rodada).
      3. **Calcular pesos** por agente com base nos sinais do snapshot:
         - Para cada agente que aparece nas mensagens válidas: `weight = base (0.33) + signal_boost`.
         - `low_balance` ativa → +0.2 para Conservative.
         - `reserve_consolidated` ativa → +0.2 para Investments.
         - `low_personal` ativa → +0.2 para QualityOfLife.
         - `marginal_impact` ativa → distribuição uniforme (sem boost, mas registra reason `"impacto_marginal"`).
         - Normalizar para somar 1.0 ao final.
      4. **Resolver `conditional`**: se mensagem tem `stance="conditional"` e `conditions`, tentar avaliar cada condição via `_evaluate_condition(condition_text, snapshot, thresholds)` (heurística simples: detectar padrões textuais do tipo "if reserve >= X" e checar; se não reconhecer o padrão → registrar caveat `unresolved_conditional`).
         - **MVP simplificação:** se a condição contém substring "reserve" e o sinal `reserve_consolidated` está ativo → resolve para `proceed`; senão fica como `proceed_with_conditions`. Evolução futura registra em `notes.md` como dívida técnica se virar problema.
      5. **Agregar stances**: contar por `stance` (favorable/against/conditional) ponderado pelo peso. Vencedora determina `recommendation`.
         - Sem mensagens válidas → `no_recommendation`.
         - Empate ponderado → `proceed_with_conditions` (default conservador para "incerteza").
      6. **Calcular `confidence`**:
         - `high` se: (a) >=2 mensagens válidas E (b) sem caveats críticos E (c) peso da recomendação vencedora >= `confidence_high_threshold_total_weight`.
         - `low` se: 0 ou 1 mensagem válida.
         - `medium` caso contrário.
      7. **Gerar caveats** finais:
         - Por `data_quality.caveats` críticos (`cashflow_projection`, `emergency_reserve`).
         - Por `solo_missing_info` (cada `AggregatedQuestion` vira um caveat `solo_missing_info`).
         - Por mensagem inválida descartada (`agent_failure`).
         - Por `conditional` não resolvido (`unresolved_conditional`).
         - Por `r2_messages` com `responds_to.type=refute` apontando agente que **não está** em `r3_messages` quando R3 não rodou (`pending_refute_after_r2`).
      8. Construir e retornar `Verdict`.
  - Helpers internos `_signal_low_balance(snapshot, thresholds) -> bool`, `_signal_reserve_consolidated(snapshot, thresholds) -> bool`, `_signal_low_personal(snapshot, thresholds) -> bool`, `_signal_marginal_impact(snapshot, thresholds) -> bool`.

- `tests/unit/debate/test_deterministic_judge.py` — cobertura conforme critérios.

**Modificar:**

- `polaris/debate/__init__.py` — re-exportar `DeterministicJudge`, `JudgeThresholds`, `Verdict`, `Recommendation`, `WeightApplied`, `Caveat`.

---

## Critérios de Aceitação

**Schema do Verdict:**

- [ ] `Verdict` é frozen dataclass com os 7 campos especificados.
- [ ] `arguments_by_agent` é dict imutável (preservado como `dict[AgentName, tuple[str, ...]]`); chaves só de agentes presentes nas mensagens válidas.
- [ ] `data_cited` é tupla ordenada alfabeticamente (sem duplicatas) das `data_used` de todas as mensagens válidas.

**Filtro `data_used` vazio:**

- [ ] Mensagem com `data_used == ()` é descartada do cálculo (não vai para `arguments_by_agent`, não conta nos pesos).
- [ ] Cada descarte gera 1 `Caveat(kind="agent_failure", detail=<contém agent + round>)`.

**Sinais e pesos:**

- [ ] `_signal_low_balance` retorna True quando `min(month.projected_balance_end for month in snapshot.cashflow_projection.months[:3]) < max(0.20 * avg_fixed_outflows_3m, R$500)`.
- [ ] `_signal_reserve_consolidated` retorna True quando `snapshot.emergency_reserve.coverage_months >= 3`.
- [ ] `_signal_low_personal` retorna True quando `snapshot.spending_patterns.personal_30d` indica < 1 transação (proxy: `personal_30d < threshold * 1`; ou usar count se exposto). MVP: `personal_30d < Decimal("100")` como proxy aproximado.
- [ ] `_signal_marginal_impact` retorna True quando `decision_request.total_value < 0.05 * avg_fixed_outflows_3m`.
- [ ] Pesos aplicados são registrados em `weights_applied` com `reason` legível (e.g., `"low_balance_active"`, `"baseline"`).
- [ ] Pesos somam 1.0 ± 0.001 (Decimal); se sem mensagens válidas, `weights_applied == ()`.

**Resolução de `conditional`:**

- [ ] Mensagem `conditional` com condição contendo substring `"reserve"` E `_signal_reserve_consolidated` True → resolvida para `proceed` (não vai para caveat `unresolved_conditional`).
- [ ] Condição não reconhecida → caveat `unresolved_conditional` com a string original.

**Recomendação:**

- [ ] 0 mensagens válidas → `recommendation == Recommendation.no_recommendation`.
- [ ] Stance `favorable` vence (peso) → `recommendation == proceed`.
- [ ] Stance `against` vence → `recommendation == reject`.
- [ ] Stance `conditional` vence E todas as conditions resolvíveis e satisfeitas → `proceed`. Senão → `proceed_with_conditions`.
- [ ] Empate ponderado → `proceed_with_conditions` (default conservador).

**Confidence:**

- [ ] 1 mensagem válida → `confidence == low`.
- [ ] 0 mensagens válidas → `confidence == low` (ou `Recommendation.no_recommendation`).
- [ ] >= 2 mensagens válidas, sem caveats críticos, peso vencedor >= 0.6 → `high`.
- [ ] >= 2 mensagens válidas com caveat crítico (data_quality em `cashflow_projection` ou `emergency_reserve`) → no máximo `medium`.

**Caveats:**

- [ ] `Caveat(kind="data_quality", detail=...)` por cada caveat crítico de `snapshot.data_quality.caveats`.
- [ ] `Caveat(kind="solo_missing_info", detail=...)` por cada `AggregatedQuestion` em `solo_missing_info`.
- [ ] `Caveat(kind="agent_failure", detail=...)` por cada mensagem descartada (sem `data_used`).
- [ ] `Caveat(kind="unresolved_conditional", detail=...)` por cada `conditional` não resolvido.
- [ ] `Caveat(kind="pending_refute_after_r2", detail=...)` quando r2 tem `responds_to.refute` apontando agente que mudou stance e r3 está vazio.

**Testes (unit, sem DB, sem LLM):**

- [ ] `test_no_messages_returns_no_recommendation_low_confidence`.
- [ ] `test_message_without_data_used_is_dropped` — `arguments_by_agent` não tem o agente; `weights_applied` não tem entrada; caveat `agent_failure` presente.
- [ ] `test_all_three_favorable_returns_proceed_high_confidence`.
- [ ] `test_all_three_against_returns_reject`.
- [ ] `test_split_returns_proceed_with_conditions_when_tie`.
- [ ] `test_low_balance_boosts_conservative_weight`.
- [ ] `test_reserve_consolidated_boosts_investments_weight`.
- [ ] `test_low_personal_boosts_qol_weight`.
- [ ] `test_marginal_impact_distributes_uniform`.
- [ ] `test_conditional_with_reserve_substring_resolved_when_reserve_active`.
- [ ] `test_conditional_unrecognized_becomes_unresolved_caveat`.
- [ ] `test_critical_caveat_caps_confidence_at_medium`.
- [ ] `test_pending_refute_after_r2_generates_caveat`.
- [ ] `test_solo_missing_info_generates_caveat`.
- [ ] `test_data_cited_is_alphabetical_unique`.
- [ ] `test_arguments_by_agent_preserves_message_order`.
- [ ] `test_thresholds_parametrizable` — passar `JudgeThresholds(low_balance_pct_of_avg_fixed=Decimal("0.5"))` muda o sinal.

---

## Fora do Escopo

- LLM judge — não há 4º agente decisor ([§6.3](../../prd.md#63-juiz-determinístico-síntese-e-ponderação)).
- Persistência do veredito — fora do MVP; veredito vive apenas em memória e vai direto pro formatter.
- Critique LLM não-vinculante (fallback futuro descrito em §6.3) — adicionar só se as regras se mostrarem rígidas demais.
- Tradução do `rationale` — formatter LLM (feature 64) faz i18n.
- Tool `get_recent_decisions` — feature 38; depende de persistência do veredito (não está em escopo aqui).
- Reavaliação dinâmica de limiares (calibração em uso) — usuário pode override via `JudgeThresholds(...)` injetado, mas UI/CLI pra mexer está fora do MVP.
- Validação semântica de `conditions` complexas (ex.: regex/parser de DSL) — MVP só reconhece padrão "reserve" textualmente; demais ficam `unresolved_conditional`.
- Suporte a `r3_messages` mudando o vencedor por `responds_to=concede` — MVP trata todas as mensagens válidas com o mesmo peso, sem boost por consenso.
