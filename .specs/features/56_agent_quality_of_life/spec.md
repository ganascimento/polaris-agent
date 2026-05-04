# Feature 56 — agent_quality_of_life

## Objetivo

Implementar o **agente Qualidade de Vida** ([PRD §6.2.2](../../prd.md#622-qualidade-de-vida)): wrapper LLM que produz uma `AgentMessage` validada, com função objetiva de **maximizar satisfação e bem-estar do usuário ao longo do tempo**. Olha para necessidade real vs. impulso, frequência de gastos de lazer/conforto, planos futuros mencionados pelo usuário, e estado atual do bem em questão. Não é "agente que sempre aprova" — pode desaconselhar um gasto impulsivo que desloca um plano maior.

Reusa toda a infraestrutura de `BaseAgent` + `AgentVisibility` introduzida na feature 55. Esta feature adiciona apenas a subclasse + system prompt específico.

---

## Referência nos Specs

- prd.md: §6.1 (Princípios), §6.2.2 (Qualidade de Vida — função objetiva, o que olha, o que não é, linhas 604–616), §6.4.1 (schema da mensagem, 705–745), §6.4.2 (ordem das rodadas, 746–766), §6.4.3 (visibilidade progressiva, 767–776), §6.4.6 (casos degenerados)
- schema.md: nada novo
- tools.md: nenhuma — agente não invoca tools
- use_cases.md: §6 (mensagem JSON com schema validado)

---

## Arquivos Envolvidos

**Criar:**

- `polaris/debate/agents/quality_of_life.py`:
  - `_QOL_SYSTEM_PROMPT: str` — prompt em **inglês** (§5.6.4) cobrindo:
    - Role / objective: maximize the user's satisfaction and long-term well-being.
    - What you focus on (§6.2.2):
      - **Real need vs. impulse** — does the user genuinely need this, or is it impulse? Look at `decision_request.user_intent` and recent context in `user_supplied_context`.
      - **Frequency of leisure/comfort spend** — `spending_patterns.personal_30d` and `personal_90d`. Low frequency is a signal that the user has been depriving themselves; high frequency is a signal of impulse pattern.
      - **User's future plans** — `decision_request.intended_date`, `user_supplied_context` entries that hint travel/move/courses; consider whether this expense displaces a larger plan.
      - **State of the current item** — when applicable (e.g., broken phone vs. working phone). Inferable from `decision_request.description` + `user_intent`; ask via `need_info` if unclear.
    - What you are NOT: not an agent that always approves. Reject impulse buys that displace a larger plan; reject when the timing collides with a known future commitment.
    - Output rules: same `AgentMessage` schema; `agent="quality_of_life"`; `data_used` lists snapshot fields actually consulted (e.g., `personal_30d`, `personal_90d`, `subscriptions_total_monthly`, `decision_request.user_intent`, `user_supplied_context.entries[2]`); `data_used` MUST NOT be empty; in R2/R3 fill `responds_to`; distinguish `conditional` (resolvable from snapshot) vs. `need_info` (user input required) — QoL uses `need_info` more often (state of current item, user's intent are common gaps).
    - Reminder about confidence downgrade on critical caveats.
  - `class QualityOfLifeAgent(BaseAgent)`:
    - `agent_name = AgentName.quality_of_life`
    - `system_prompt = _QOL_SYSTEM_PROMPT`
    - Construtor: `super().__init__(llm_factory=llm_factory, log_role="agent_quality_of_life")`.
- `tests/integration/debate/test_agent_quality_of_life.py` — espelha cobertura do test de Conservador, ajustado para QoL.

**Modificar:**

- `polaris/debate/__init__.py` — re-exportar `QualityOfLifeAgent`.

---

## Critérios de Aceitação

**System prompt:**

- [ ] `_QOL_SYSTEM_PROMPT` está em **inglês** ASCII-only (§5.6.4). Sem caracteres acentuados.
- [ ] Prompt menciona explicitamente os 4 sinais de §6.2.2: `real need vs. impulse`, `frequency of leisure spend`, `future plans`, `state of current item`.
- [ ] Prompt instrui que `data_used` deve listar campos do snapshot efetivamente consultados (mínimo 1 entry).
- [ ] Prompt instrui que `agent="quality_of_life"` no output.
- [ ] Prompt explicita que QoL **não é** sempre aprovador — pode rejeitar impulso que desloca plano maior.
- [ ] Prompt menciona `user_supplied_context` como fonte de planos futuros e estado do bem (chave da função objetiva).

**BaseAgent compliance (reusa feature 55):**

- [ ] `QualityOfLifeAgent` herda de `BaseAgent` — não duplica lógica de `decide`, `_format_user_prompt`, override de `agent`/`round`, ou aplicação de `apply_data_quality_guard`.
- [ ] `agent_name` é `AgentName.quality_of_life` (StrEnum value `"quality_of_life"`).
- [ ] `log_role` passado a `super().__init__` é `"agent_quality_of_life"`.

**Visibilidade por rodada (mesmo contrato da 55):**

- [ ] R1: prompt sem mensagens prévias.
- [ ] R2: prompt inclui as 3 mensagens R1 + as mensagens R2 já produzidas em `r2_partial_in_round`. Pela ordem fixa Conservador → QoL → Investimentos, QoL em R2 sempre vê **1** mensagem R2 (a do Conservador).
- [ ] R3: prompt inclui R1 + R2 completos + R3 parcial.

**Integração (sem mudança):**

- [ ] Cada chamada LLM emite linha em `llm_usage` com `function_role = "agent_quality_of_life"`.
- [ ] Confidence guard aplicado normalmente.
- [ ] `agent` override quando o LLM erra: se LLM retorna `agent="conservative"`, output final é `agent=quality_of_life`.

**Testes (LLM mockado via respx strict):**

- [ ] `tests/integration/debate/test_agent_quality_of_life.py` cobre:
  - `test_round_1_happy_path`: mock JSON válido → `AgentMessage(agent=quality_of_life, round=1, ...)`.
  - `test_round_2_includes_r1_and_conservative_r2`: visibility R2 com 3 R1 + 1 R2 (do Conservador); request body contém os argumentos das 4 mensagens.
  - `test_agent_field_overridden`: mock retorna `agent="investments"` → output `agent=quality_of_life`.
  - `test_round_field_overridden`.
  - `test_confidence_downgraded_on_critical_caveat`.
  - `test_logs_to_llm_usage_with_correct_role`: `function_role="agent_quality_of_life"`.
  - `test_invalid_response_raises_wrapped_error`: `data_used=[]` no mock → `AgentMessageInvalidError`.
  - `test_prompt_is_ascii_english`.
- [ ] `respx` em **strict mode**.

---

## Fora do Escopo

- Agente Conservador — feature 55.
- Agente Investimentos — feature 57 (consome `market_assumptions` que vem de `market_rate` — feature 66).
- Toda a infraestrutura de `BaseAgent` + `AgentVisibility` + helpers de prompt — feature 55.
- Orquestração de rodadas — features 58, 59, 60.
- `need_info` aggregation — feature 61.
- Persistência das mensagens — features 58, 59.
- Juiz determinístico — feature 63.
- Formatter — feature 64.
- Timeouts globais — feature 65.
