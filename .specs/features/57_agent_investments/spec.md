# Feature 57 — agent_investments

## Objetivo

Implementar o **agente Investimentos / Mercado** ([PRD §6.2.3](../../prd.md#623-investimentos--mercado)): wrapper LLM que produz uma `AgentMessage` validada, com função objetiva de **maximizar o retorno esperado do capital disponível**. Olha para rentabilidade esperada (renda fixa via `cdi_yearly`/`selic_yearly`/`user_benchmark_pct_of_cdi`), valor futuro do dinheiro (inflação via `inflation_yearly`, juros compostos), cenário macro e custo de oportunidade. Entrega comparativos concretos no formato "R$ X hoje ≈ R$ Y em N anos a Z%".

Reusa toda a infraestrutura de `BaseAgent` + `AgentVisibility` introduzida na feature 55. Esta feature adiciona apenas a subclasse + system prompt específico, com a particularidade de consumir `snapshot.market_assumptions` (populado pela feature 53 a partir de `MarketRateRepository.list_all`, feature 66) e degradar para `confidence ≠ high` quando `data_quality.has_market_rates is False`.

Esta feature **fecha o trio de agentes** (Conservador, QoL, Investimentos), destravando feature 58 (R1 paralela).

---

## Referência nos Specs

- prd.md: §6.1 (Princípios — agentes investigam antes de opinar; podem mudar de posição, linhas 581–588), §6.2.3 (Investimentos / Mercado — função objetiva, sinais, entrega comparativa, fonte estática `market_rate`, linhas 617–631), §6.4.1 (schema da mensagem, 705–745), §6.4.2 (visibilidade por rodada, 746–766), §6.4.3 (visibilidade progressiva, 767–776), §6.4.6 (casos degenerados, 799–809), §5.6.4 (inglês, 472–513)
- schema.md: nada novo; consome `market_rate` via `Snapshot.market_assumptions` (não acessa DB direto)
- tools.md: nenhuma — agente não invoca tools; `get_market_rates`/`update_market_rate` (feature 66) são consumidos **antes** do debate, pelo snapshot
- use_cases.md: §6 (mensagem JSON com schema validado; agente malformado descartado), §2 (bootstrap pré-popula `market_rate`)

---

## Arquivos Envolvidos

**Criar:**

- `polaris/debate/agents/investments.py`:
  - `_INVESTMENTS_SYSTEM_PROMPT: str` — prompt em **inglês** ASCII-only (§5.6.4) cobrindo:
    - Role / objective: maximize the expected return on available capital.
    - Inputs you have: snapshot (8 fields) — focus on `cashflow_projection.current_balance` (capital available), `market_assumptions.rates` (cdi_yearly, selic_yearly, inflation_yearly, user_benchmark_pct_of_cdi), `decision_request` (amount the user wants to spend now), prior agent messages by round.
    - Focus areas (4 signals from §6.2.3):
      - **Expected return on capital** if the money were invested instead of spent now. Use `user_benchmark_pct_of_cdi` × `cdi_yearly` as the user's effective fixed-income rate.
      - **Macro scenario / market conditions**. Read selic_yearly and inflation_yearly to frame whether real rates are high or low.
      - **Future value of money**. Compute `FV = PV × (1 + r)^n` for representative horizons (1, 3, 5 years) using the user's effective rate. Always net of inflation when relevant ("real return").
      - **Relevant opportunities**. If `cdi_yearly > inflation_yearly + 5%`, fixed income is attractive; if not, signal that the opportunity cost is lower.
    - Delivery format: include in `key_arguments` at least one **concrete comparative** in the form "R$ X today is approximately R$ Y in N years at Z%/year" or the English equivalent ("$X today ≈ $Y in N years at Z%/year"). Numerical reasoning is part of the contract — vague "you'd get more interest" is rejected.
    - What you are NOT: not an agent that always rejects spending. If the amount is small relative to `current_balance` and the user has no liquidity stress, the opportunity cost may be irrelevant — be `favorable`.
    - Output rules: `AgentMessage` schema; `agent="investments"`; `data_used` lists snapshot fields actually consulted (e.g., `current_balance`, `market_assumptions.cdi_yearly`, `market_assumptions.inflation_yearly`); `data_used` MUST NOT be empty; in R2/R3 fill `responds_to`; distinguish `conditional` (resolvable from snapshot) vs. `need_info` (user input required, e.g., investment horizon).
    - Reminder about confidence downgrade on critical caveats (`cashflow_projection`, `emergency_reserve`).
    - **Special degradation:** when `data_quality.has_market_rates is False` (no rates available in snapshot), the agent must NOT return `confidence="high"` — instead use `medium` at most, and add a caveat to `key_arguments` explaining that rates are missing.
  - `class InvestmentsAgent(BaseAgent)`:
    - `agent_name: ClassVar[AgentName] = AgentName.investments`
    - `system_prompt: ClassVar[str] = _INVESTMENTS_SYSTEM_PROMPT`
    - Construtor: `super().__init__(llm_factory=llm_factory, log_role="agent_investments")`.
- `tests/integration/debate/test_agent_investments.py` — espelha cobertura dos testes de Conservador/QoL, ajustado para Investimentos com cenários de market_assumptions populado e vazio.

**Modificar:**

- `polaris/debate/__init__.py` — re-exportar `InvestmentsAgent`.

---

## Critérios de Aceitação

**System prompt:**

- [ ] `_INVESTMENTS_SYSTEM_PROMPT` está em **inglês** ASCII-only (§5.6.4). `assert all(ord(c) < 128 for c in PROMPT_TEXT)` passa.
- [ ] Prompt menciona explicitamente os 4 sinais de §6.2.3: `expected return`, `macro scenario`, `future value of money` (ou `time value of money`), `opportunity cost`.
- [ ] Prompt instrui o uso de comparativos numéricos no formato "R$ X today ≈ R$ Y in N years at Z%/year".
- [ ] Prompt menciona explicitamente as 4 chaves do `market_assumptions`: `cdi_yearly`, `selic_yearly`, `inflation_yearly`, `user_benchmark_pct_of_cdi`.
- [ ] Prompt instrui que `data_used` deve listar campos do snapshot efetivamente consultados (mínimo 1 entry).
- [ ] Prompt instrui que `agent="investments"` no output.
- [ ] Prompt explicita que Investimentos **não é** sempre contrário ao gasto — pode ser `favorable` quando o valor é pequeno relativo ao `current_balance`.
- [ ] Prompt instrui rebaixar `confidence` quando `data_quality.has_market_rates is False`.

**BaseAgent compliance (reusa feature 55):**

- [ ] `InvestmentsAgent` herda de `BaseAgent` — não duplica lógica de `decide`, `_format_user_prompt`, override de `agent`/`round`, ou aplicação de `apply_data_quality_guard`. (`assert "decide" not in InvestmentsAgent.__dict__`.)
- [ ] `agent_name` é `AgentName.investments` (StrEnum value `"investments"`).
- [ ] `log_role` passado a `super().__init__` é `"agent_investments"`.

**Visibilidade por rodada (mesmo contrato da 55):**

- [ ] R1: prompt sem mensagens prévias.
- [ ] R2: prompt inclui as 3 mensagens R1 + as mensagens R2 já produzidas em `r2_partial_in_round`. Pela ordem fixa Conservador → QoL → Investimentos, Investimentos em R2 sempre vê **2** mensagens R2 (Conservador e QoL).
- [ ] R3: prompt inclui R1 + R2 completos + R3 parcial.

**Integração (sem mudança):**

- [ ] Cada chamada LLM emite linha em `llm_usage` com `function_role = "agent_investments"` (verificável via `respx`/mock).
- [ ] `apply_data_quality_guard` aplicado normalmente (`high` → `medium` quando caveat crítico em `cashflow_projection` ou `emergency_reserve`).
- [ ] `agent` override quando o LLM erra: se LLM retorna `agent="conservative"`, output final é `agent=investments`.
- [ ] `round` override quando o LLM erra.
- [ ] `AgentMessageInvalidError` propagada quando o LLM retorna `data_used=[]` ou outro shape inválido.

**Consumo de market_assumptions:**

- [ ] Quando `snapshot.market_assumptions.rates` está populado (4 entries: cdi/selic/inflation/user_benchmark), o prompt enviado ao LLM contém os valores como parte do JSON do snapshot (verificável via mock — substring check em `request body`).
- [ ] Quando `snapshot.market_assumptions.rates == ()` (sem rates), o prompt **ainda é enviado** (não falha) — o agente deve degradar a resposta. Esta feature não bloqueia a chamada; o guard de degradação é responsabilidade do prompt + `apply_data_quality_guard` (que age em caveats de `cashflow_projection`/`emergency_reserve`, não em `market_assumptions`).

**Testes (LLM mockado via `unittest.mock.patch` — pattern consolidado em notes.md / features 55-56):**

- [ ] `tests/integration/debate/test_agent_investments.py` cobre:
  - `test_round_1_happy_path`: snapshot rico com market populated, mock retorna JSON válido com `agent="investments"`, `stance="against"` (rejeita por custo de oportunidade alto); output é `AgentMessage` correta.
  - `test_round_2_includes_r1_and_two_r2`: visibility R2 com 3 R1 + 2 R2 (Conservador + QoL em `r2_partial_in_round`); request body contém os argumentos de todas as 5 mensagens.
  - `test_market_assumptions_in_prompt`: snapshot com rates populadas → prompt contém `cdi_yearly`, `selic_yearly`, `inflation_yearly`, `user_benchmark_pct_of_cdi` como substring.
  - `test_agent_field_overridden`: mock retorna `agent="conservative"` → output `agent=investments`; log `WARNING` emitido.
  - `test_round_field_overridden`.
  - `test_confidence_downgraded_on_critical_caveat`: snapshot com caveat `cashflow_projection`, mock `confidence="high"` → output `medium`.
  - `test_confidence_high_unchanged_when_only_market_caveat`: caveat só em `market_assumptions`, mock `confidence="high"` → output **mantém `high`** (guard só age em campos críticos; degradação por market é responsabilidade do prompt, não do guard).
  - `test_invalid_response_raises_wrapped_error`: `data_used=[]` no mock → `AgentMessageInvalidError`.
  - `test_logs_to_llm_usage_with_correct_role`: mock factory chamado com `role="agent_investments"`.
  - `test_prompt_is_ascii_english`: instanciar `InvestmentsAgent`, asseverar `all(ord(c) < 128 for c in InvestmentsAgent.system_prompt)`.
  - `test_prompt_mentions_market_keys`: substring assertions em system prompt: `cdi_yearly`, `selic_yearly`, `inflation_yearly`, `user_benchmark_pct_of_cdi`.
  - `test_prompt_mentions_comparatives`: substring `"in N years"` ou `"at Z%/year"` (ou outra convenção do prompt) que documenta o formato comparativo.
  - `test_does_not_duplicate_logic`: `assert "decide" not in InvestmentsAgent.__dict__`.
- [ ] LLM **nunca** chamado de verdade. Patch em `polaris.debate.agents._base.structured_output` (pattern já estabelecido).

---

## Fora do Escopo

- Agente Conservador — feature 55.
- Agente Qualidade de Vida — feature 56.
- Toda a infraestrutura de `BaseAgent` + `AgentVisibility` + helpers de prompt — feature 55.
- Bootstrap e CRUD da tabela `market_rate` (CLI + tools `get_market_rates`/`update_market_rate`) — feature 66.
- Snapshot building (lê `market_rate` e popula `market_assumptions`) — feature 53.
- Schema da mensagem — feature 54.
- Confidence guard implementação — feature 54.
- Orquestração de R1 (3 agentes em paralelo) — feature 58.
- Orquestração de R2 (sequencial, ordem fixa) — feature 59.
- R3 condicional (gatilho duplo) — feature 60.
- `need_info` aggregation (pausa do debate, pergunta no chat) — feature 61.
- Persistência das mensagens em `debate_session.r1_messages`/`r2_messages` — features 58, 59.
- Juiz determinístico — feature 63.
- Formatter LLM — feature 64.
- Timeouts globais — feature 65.
- Cálculo numérico determinístico de FV / PV (o agente é LLM, não calculadora — o prompt instrui o formato, mas a aritmética é o LLM que faz; futura feature poderia adicionar um tool `calc_future_value` se a precisão importar, mas está fora do MVP).
- Feed automático de taxas via API externa — fora do MVP por decisão explícita do PRD §6.2.3.
