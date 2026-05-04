# Tasks — Feature 56: agent_quality_of_life

## Antes de Começar

Ler antes de escrever qualquer código:

- `CLAUDE.md` — convenções gerais. Ler especificamente:
  - "Convenções de código" — código em inglês, prompts em inglês ASCII-only (§5.6.4); LLM via wrapper.
- `.specs/features/56_agent_quality_of_life/spec.md` — contrato e critérios.
- `.specs/features/55_agent_conservative/spec.md` — esta feature reusa `BaseAgent` e padrões de teste estabelecidos lá. **Não duplicar lógica.**
- `.specs/prd.md` §6.1 (581–588), §6.2.2 (604–616), §6.4.1 (705–745), §6.4.2 (746–766), §6.4.3 (767–776), §5.6.4 (472–513).
- `polaris/debate/agents/_base.py` (após 55) — `BaseAgent`, `AgentVisibility`. **Apenas instanciar — não modificar.**
- `polaris/debate/agents/conservative.py` (após 55) — referência de estilo para a subclasse.
- `tests/integration/debate/test_agent_conservative.py` (após 55) — referência de estrutura de testes (mocks `respx` strict).
- `.specs/notes.md` — Padrões reutilizáveis (mock LLM via respx strict).

---

## Plano de Execução

2 grupos. **TDD aplica** — agente é unidade testável com LLM mockado.

- **Grupo 1 (sequencial):** testes do `QualityOfLifeAgent`. **Pausa para aprovação.**
- **Grupo 2 (sequencial após 1):** subclasse + system prompt + re-export.

**Dependências:** features 10, 14, 53, 54, 55 todas `concluida`. `BaseAgent` e `AgentVisibility` precisam estar disponíveis.

---

### Grupo 1 — Testes (one agent)

**Tarefa:** Escrever testes antes da implementação.

1. Criar `tests/integration/debate/test_agent_quality_of_life.py`. Reusar helpers de `test_agent_conservative.py` quando viável (extrair para `tests/integration/debate/_agent_test_helpers.py` se ainda não existir):
   - `_make_snapshot(*, with_critical_caveat=False, with_market_only_caveat=False) -> Snapshot`.
   - `_mock_llm_response(json_payload, *, route)` — registra a resposta no `respx_mock`.
2. Testes:
   - `test_round_1_happy_path`: mock retorna JSON válido com `agent="quality_of_life"`, `stance="favorable"`; output é `AgentMessage` com esses valores.
   - `test_round_2_includes_r1_and_conservative_r2`: visibility R2 com 3 mensagens R1 + 1 mensagem R2 do Conservador (em `r2_partial_in_round`); afirmar que o request body capturado contém os `key_arguments` de todas as 4 mensagens (substring).
   - `test_agent_field_overridden`: mock retorna `agent="investments"`; output tem `agent=quality_of_life`; log `WARNING` emitido.
   - `test_round_field_overridden`: mock retorna `round=3`, visibility.round=2 → output `round=2`.
   - `test_confidence_downgraded_on_critical_caveat`: snapshot com caveat `cashflow_projection`, mock `confidence="high"` → output `medium`.
   - `test_confidence_high_unchanged_when_only_market_caveat`.
   - `test_invalid_response_raises_wrapped_error`: `data_used=[]` no mock → `AgentMessageInvalidError`.
   - `test_logs_to_llm_usage_with_correct_role`: `function_role="agent_quality_of_life"`.
   - `test_prompt_is_ascii_english`: instanciar `QualityOfLifeAgent`, asseverar `all(ord(c) < 128 for c in QualityOfLifeAgent.system_prompt)`.
   - `test_prompt_mentions_qol_signals`: asseverar substring em system prompt: `"real need"`, `"impulse"`, `"future plans"`, `"current item"` (case-insensitive).
3. `respx` em **strict mode**.
4. Rodar `.venv/bin/pytest tests/integration/debate/test_agent_quality_of_life.py -v`. Esperado: **vermelho**.

**Convenções obrigatórias:**

- LLM mockado via `respx`; nunca chama provider real.
- Código em inglês.

**Pausa para aprovação.** Não implementar produção neste grupo.

---

### Grupo 2 — QualityOfLifeAgent (one agent, sequencial após 1)

**Tarefa:** Subclass + system prompt definitivo + re-export.

1. Criar `polaris/debate/agents/quality_of_life.py`:
   - Imports: `from typing import ClassVar`; `BaseAgent` de `_base`; `AgentName` de `polaris.debate.domain.agent_message`.
   - `_QOL_SYSTEM_PROMPT = """..."""` — string multiline em inglês ASCII-only. Conteúdo:
     1. Role/objective: maximize the user's satisfaction and long-term well-being.
     2. Inputs: snapshot (8 fields) + prior agent messages by round.
     3. Focus areas (4 signals from §6.2.2):
        - **Real need vs. impulse** — read `decision_request.description`, `decision_request.user_intent`, `user_supplied_context.entries`. Impulse signals: vague intent, recent emotional context, no broken/missing baseline.
        - **Frequency of leisure/comfort spend** — `spending_patterns.personal_30d`, `personal_90d`. Low recent personal spend supports `favorable`; high frequency + new request signals impulse.
        - **Future plans** — `decision_request.intended_date`, `user_supplied_context` mentions of travel/move/courses/large goals. If this expense displaces a known plan → `against` or `conditional`.
        - **State of current item** — phone broken vs. working, computer slow vs. fine, etc. Inferable from `decision_request.description`. If uncertain → `need_info`.
     4. What you are NOT: not an agent that always approves. Reject impulse displacing larger plans; reject timing collisions with known future commitments.
     5. Output rules:
        - Use `AgentMessage` schema; `agent="quality_of_life"`; `round=<provided>`.
        - `data_used` lists actual fields consulted (min 1; example: `personal_30d`, `subscriptions_total_monthly`, `decision_request.user_intent`).
        - In R2/R3 fill `responds_to` referencing the specific `argument_idx`.
        - `conditional` when condition resolvable from snapshot; `need_info` when user input is required (state of item, user intent often gap here).
        - `confidence` downgraded automatically if `data_quality` has critical caveats — but you should still produce coherent reasoning.
   - `class QualityOfLifeAgent(BaseAgent)`:
     - `agent_name: ClassVar[AgentName] = AgentName.quality_of_life`
     - `system_prompt: ClassVar[str] = _QOL_SYSTEM_PROMPT`
     - `def __init__(self, *, llm_factory): super().__init__(llm_factory=llm_factory, log_role="agent_quality_of_life")`.
2. Atualizar `polaris/debate/__init__.py`:
   - Adicionar `QualityOfLifeAgent` ao re-export.
3. Validar `assert all(ord(c) < 128 for c in _QOL_SYSTEM_PROMPT)` (já coberto pelo teste, mas pode validar manualmente em REPL durante desenvolvimento).
4. Rodar `.venv/bin/pytest tests/integration/debate -v` → **verde**.
5. Rodar `.venv/bin/ruff check polaris tests` → sem erros.

**Convenções obrigatórias:**

- Prompt em inglês ASCII-only.
- Classe fina: só system prompt + delegação ao `BaseAgent`. **Sem duplicação** de lógica.
- Sem comentários óbvios.

---

## Condição de Conclusão

- Todos os critérios de aceitação em `spec.md` satisfeitos.
- `.venv/bin/pytest tests/integration/debate -v` passa.
- `.venv/bin/ruff check polaris tests` passa.
- Atualizar `.specs/state.md`: feature 56 → `concluida`.
