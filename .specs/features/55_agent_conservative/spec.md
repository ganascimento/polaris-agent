# Feature 55 — agent_conservative

## Objetivo

Implementar o **agente Conservador** ([PRD §6.2.1](../../prd.md#621-conservador)): wrapper LLM que recebe um `Snapshot` (feature 53) + visibilidade da rodada atual (R1: só snapshot; R2/R3: + mensagens prévias) e produz uma `AgentMessage` validada (feature 54). Sua função objetiva é **minimizar risco financeiro e preservar estabilidade**, com foco em risco de atraso, reserva de emergência, uso de juros/rotativo e volatilidade. Não é "agente que sempre nega" — pode ser `favorable` quando a saúde financeira está sólida.

Esta feature entrega o agente **isolado** (1 chamada LLM por rodada). Orquestração de R1/R2/R3 (paralelismo, ordem fixa, condições de R3) é responsabilidade das features 58/59/60. Esta feature só responde "dada esta visibilidade, qual minha mensagem".

---

## Referência nos Specs

- prd.md: §6.1 (Princípios — agentes investigam antes de opinar; podem mudar de posição), §6.2.1 (Conservador — função objetiva, o que olha, o que não é, linhas 591–603), §6.4.1 (schema da mensagem que o agente produz, 705–745), §6.4.2 (visibilidade por rodada, 746–766), §6.4.3 (visibilidade progressiva, 767–776), §6.4.6 (casos degenerados — agente malformado descartado, timeout sem retry)
- schema.md: nada novo; o agente lê de `Snapshot` (feature 53) e produz `AgentMessage` (feature 54). Persistência em `debate_session.r1_messages`/`r2_messages` é responsabilidade de 58/59
- tools.md: nenhuma — agente não invoca tools. Função calling não é usada aqui; a chamada LLM é `with_structured_output(AgentMessage)`
- use_cases.md: §6 (mensagem JSON com schema validado; agente malformado descartado)

---

## Arquivos Envolvidos

**Criar:**

- `polaris/debate/agents/__init__.py` — vazio.
- `polaris/debate/agents/_base.py` — base genérica (será reusada por features 56, 57). Convenção: prefixo `_` indica módulo interno da slice.
  - `@dataclass(frozen=True) class AgentVisibility(round: Literal[1, 2, 3], r1_messages: tuple[AgentMessage, ...] = (), r2_messages: tuple[AgentMessage, ...] = (), r2_partial_in_round: tuple[AgentMessage, ...] = ())` — visibilidade que o agente recebe por rodada conforme §6.4.3. R1: tudo vazio. R2: `r1_messages` populado, `r2_partial_in_round` contém mensagens R2 dos agentes que já falaram nesta rodada. R3: tudo populado.
  - `class BaseAgent(ABC)` com:
    - Construtor `__init__(self, *, llm_factory: Callable[[], BaseChatModel], log_role: str)` — recebe factory que retorna `BaseChatModel` configurado pelo wrapper `polaris.llm` (orçamento, retry, structured output). `log_role` é o valor para `llm_usage.function_role`.
    - Atributo abstrato `agent_name: AgentName` (subclasse define; classe-level — `agent_name = AgentName.conservative`).
    - Atributo abstrato `system_prompt: str` (subclasse define).
    - Método final `decide(self, *, snapshot: Snapshot, visibility: AgentVisibility, deadline_s: float) -> AgentMessage`:
      1. Monta o prompt do usuário a partir de `snapshot` + `visibility` (helpers privados na base — `_format_snapshot(snapshot)` e `_format_visibility(visibility)`).
      2. Invoca `llm.with_structured_output(PydanticAgentMessage)` com timeout `deadline_s`.
      3. Recebe a resposta, valida (já vem validada pelo Pydantic + structured output da feature 14), converte para domain via `AgentMessageMapper.to_domain(...)`.
      4. **Aplica overrides estruturais**: força `msg.agent == self.agent_name` (se LLM colocou `agent` errado, sobrescreve via `dataclasses.replace`); força `msg.round == visibility.round`. Loga `WARNING` se houve override.
      5. Aplica `apply_data_quality_guard(msg, snapshot.data_quality)`.
      6. Retorna `AgentMessage` (domain).
    - Método **não** captura exceção de timeout/validação — propaga para o orquestrador (que decide `descartar` vs. `retry`, conforme §6.4.6).
- `polaris/debate/agents/conservative.py`:
  - `_CONSERVATIVE_SYSTEM_PROMPT: str` — prompt em **inglês** (convenção §5.6.4: identifiers que trafegam ao LLM são em inglês; texto pro usuário fica na camada i18n). Conteúdo:
    - Define a função objetiva: minimize financial risk and preserve stability.
    - Lista o que o agente **olha** (§6.2.1):
      - Risk of bill arrears (`fixed_expense_entry` overdue or near due_date with insufficient projected balance).
      - Emergency reserve level (`emergency_reserve.coverage_months` vs. `target_months`).
      - Use of revolving credit / interest accrual (signals from `credit_card_invoice`, `bank_transaction`).
      - Volatility of recent spending (`spending_patterns.recent_anomalies`, divergence between `avg_30d` and `avg_90d`).
    - Define o que **não é**: not an agent that always blocks. If financial health is solid and personal spending is low (`spending_patterns.personal_30d`), the conservative agent can be `favorable` to a quality-of-life or self-investment expense.
    - Reforça princípios §6.1: investigate before opining, allow stance change between rounds, explainability (every recommendation must cite `data_used`).
    - Restringe output ao schema `AgentMessage`: agent must equal `"conservative"`; round must match the current round; `data_used` must list the snapshot fields actually consulted (e.g., `current_balance`, `coverage_months`, `recent_anomalies[2].pct_above_avg`).
    - Distinção `conditional` vs. `need_info` repetida em prompt (§6.4.1).
    - Lembrete sobre rebaixamento de `confidence` quando `data_quality` tem caveats críticos.
  - `class ConservativeAgent(BaseAgent)`:
    - `agent_name = AgentName.conservative`
    - `system_prompt = _CONSERVATIVE_SYSTEM_PROMPT`
    - Construtor delegado para `super().__init__(llm_factory=..., log_role="agent_conservative")`.
- `tests/integration/debate/test_agent_conservative.py` — teste com LLM mockado via `respx` strict. Valida prompt enviado, schema da resposta, override de `agent`/`round`, aplicação do confidence guard.

**Modificar:**

- `polaris/debate/__init__.py` — re-exportar `ConservativeAgent`, `AgentVisibility`, `BaseAgent`.
- `polaris/db/enums.py` — verificar que `function_role` em `llm_usage` aceita `"agent_conservative"` (já listado em schema.md §llm_usage; **não duplicar**).
- `polaris/llm/...` (feature 14) — confirmar que o wrapper expõe método/factory que retorna `BaseChatModel` com `with_structured_output` aplicável e respeita o `function_role` no logging para `llm_usage`. **Não modificar** — apenas confirmar que a integração é viável.

---

## Critérios de Aceitação

**System prompt:**

- [ ] `_CONSERVATIVE_SYSTEM_PROMPT` está em **inglês** (§5.6.4). Sem texto pt-BR. Verificável por `assert all(ord(c) < 128 for c in PROMPT_TEXT)` ou check ASCII-only nos testes (caracteres acentuados não permitidos).
- [ ] Prompt menciona explicitamente: `risk of arrears`, `emergency reserve`, `revolving credit`, `volatility` (4 sinais de §6.2.1).
- [ ] Prompt instrui que `data_used` deve listar campos do snapshot efetivamente consultados.
- [ ] Prompt instrui o agente a usar `agent="conservative"` no output.
- [ ] Prompt explicita que o Conservador **não é** sempre contrário — pode ser `favorable` quando saúde financeira é sólida e gastos pessoais estão baixos.

**BaseAgent (reutilizável por 56 e 57):**

- [ ] `AgentVisibility(round=1)` aceita `r1_messages=()`, `r2_messages=()`, `r2_partial_in_round=()` como default. R2 com `r1_messages=()` levanta `ValueError("R1 messages required in round 2")`. R3 com `r2_messages=()` levanta `ValueError`.
- [ ] `BaseAgent.decide` chama `llm.with_structured_output(PydanticAgentMessage)` exatamente uma vez (verificável via `respx`).
- [ ] Quando o LLM retorna `agent="quality_of_life"` por engano e `self.agent_name == AgentName.conservative`, o output final tem `agent == AgentName.conservative` (override) e um log `WARNING` foi emitido contendo `"agent override"` ou similar.
- [ ] Quando o LLM retorna `round=2` mas `visibility.round == 1`, o output final tem `round == 1` (override) com log `WARNING`.
- [ ] `apply_data_quality_guard` é chamado **depois** dos overrides; output final reflete o guard.
- [ ] `BaseAgent.decide` propaga `AgentMessageInvalidError` se a deserialização da resposta LLM falhar (não captura). Propaga `TimeoutError`/`asyncio.TimeoutError` quando excede `deadline_s` (não captura).

**Visibilidade por rodada (§6.4.3):**

- [ ] R1: prompt enviado ao LLM contém o snapshot mas **nenhuma** mensagem de outros agentes. `_format_visibility(visibility)` em R1 retorna marcador como `"<no prior messages>"` ou string vazia controlada.
- [ ] R2: prompt contém as 3 mensagens R1 + as mensagens R2 já produzidas nesta rodada (na ordem fixa Conservador → QoL → Investimentos). Se Conservador é o primeiro a falar em R2, `r2_partial_in_round=()` — prompt não inclui nenhuma R2.
- [ ] R3: prompt contém R1 completo + R2 completo + R3 parcial.
- [ ] Em R2/R3, o prompt instrui o agente a preencher `responds_to` (§6.4.1: obrigatório) — mas a validação dura é do schema (feature 54).

**Logging e LLM usage:**

- [ ] Cada chamada LLM emite uma linha em `llm_usage` com `function_role = "agent_conservative"`. Verificável após `respx` mock + checagem do registro.
- [ ] Em sucesso, `output_tokens > 0` e `error IS NULL`.
- [ ] Em falha (LLM erro, timeout, schema invalid), `error` é populado com mensagem curta e `output_tokens = 0`. (Esta linha é gravada pelo wrapper de `polaris.llm`, não pelo agente — a feature só verifica que a integração está correta.)

**Confidence guard:**

- [ ] Quando o snapshot tem `data_quality.caveats` contendo caveat crítico (`cashflow_projection` ou `emergency_reserve`) e o LLM retorna `confidence="high"`, output final tem `confidence == Confidence.medium`.

**Integração com feature 14 (structured output):**

- [ ] `ConservativeAgent` usa o wrapper de structured output da feature 14 — não chama `provider.invoke` direto. Verificável por inspeção de imports (`from polaris.llm import ...`).
- [ ] Retry de structured output (até 2 re-prompts em schema invalid, conforme feature 14) é gerenciado pelo wrapper, não pela feature 55. O agente não duplica esta lógica.

**Testes (LLM mockado via respx strict):**

- [ ] `tests/integration/debate/test_agent_conservative.py` cobre:
  - `test_round_1_happy_path`: snapshot rico, mock retorna JSON válido, output é `AgentMessage` com `agent=conservative`, `round=1`, todos os campos populados; `respx` registra **1** chamada outbound.
  - `test_round_2_includes_r1_messages_in_prompt`: prompt enviado contém marcadores das 3 mensagens R1 (verificável via `respx` matched request body).
  - `test_round_2_partial_r2_visible`: visibility com 1 mensagem R2 (de QoL) → prompt contém essa mensagem.
  - `test_agent_field_overridden`: mock retorna `agent="quality_of_life"`, output final tem `agent=conservative` e log `WARNING` é emitido.
  - `test_round_field_overridden`: mock retorna `round=2`, visibility.round=1 → output final tem `round=1`.
  - `test_confidence_downgraded_on_critical_caveat`: snapshot com caveat `cashflow_projection`, mock retorna `confidence="high"` → output `confidence=medium`.
  - `test_confidence_high_unchanged_when_only_market_caveat`: caveat só em `market_assumptions`, mock retorna `high` → output ainda `high`.
  - `test_invalid_response_raises_wrapped_error`: mock retorna JSON com `data_used=[]` → `AgentMessageInvalidError` propagada.
  - `test_logs_to_llm_usage_with_correct_role`: após chamada bem-sucedida, query em `llm_usage` retorna ≥ 1 linha com `function_role="agent_conservative"`.
- [ ] `respx` em **strict mode** — toda chamada outbound não-mockada falha o teste.

---

## Fora do Escopo

- Agente Qualidade de Vida — feature 56.
- Agente Investimentos — feature 57.
- Orquestração de R1 (3 agentes em paralelo) — feature 58.
- Orquestração de R2 (sequencial, ordem fixa) — feature 59.
- R3 condicional (gatilho duplo) — feature 60.
- `need_info` aggregation (pausa do debate, pergunta no chat) — feature 61.
- Persistência das mensagens em `debate_session.r1_messages`/`r2_messages` — features 58, 59 escrevem via `AgentMessageMapper.to_json`.
- Juiz determinístico — feature 63.
- Formatter LLM — feature 64.
- Timeouts globais (deadline 150s) — feature 65; aqui o agente apenas aceita `deadline_s` como argumento e propaga `TimeoutError`.
- Snapshot building — feature 53.
- Schema da mensagem — feature 54.
- LLM wrapper, structured output retry, budget gate — features 10–14.
