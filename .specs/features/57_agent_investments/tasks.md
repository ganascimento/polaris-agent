# Tasks — Feature 57: agent_investments

## Antes de Começar

Ler antes de escrever qualquer código:

- `CLAUDE.md` — convenções gerais. Ler especificamente:
  - "Convenções de código" — código em inglês, prompts em inglês ASCII-only (§5.6.4 do PRD); LLM via wrapper.
  - "LLM" — toda chamada passa pelo wrapper que respeita budget gate + registra em `llm_usage`. **Nunca** chamar provider direto.
  - "Layout interno de uma slice" — `polaris/debate/agents/` é módulo interno da slice.
- `.specs/features/57_agent_investments/spec.md` — contrato e critérios.
- `.specs/features/55_agent_conservative/spec.md` e `56_agent_quality_of_life/spec.md` — esta feature reusa `BaseAgent` e segue o mesmo padrão de subclasse fina + system prompt. **Não duplicar lógica.**
- `.specs/features/53_debate_snapshot/spec.md` e `66_market_rate_table_tools/spec.md` — entendimento de como `Snapshot.market_assumptions` é populado a partir de `market_rate` via `MarketRateRepository.list_all`.
- `.specs/prd.md` §6.1 (581–588), §6.2.3 (617–631 — função objetiva e sinais), §6.4.1 (705–745), §6.4.2 (746–766), §6.4.3 (767–776), §6.4.6 (799–809), §5.6.4 (472–513).
- `polaris/debate/agents/_base.py` — `BaseAgent`, `AgentVisibility`. **Apenas instanciar — não modificar.**
- `polaris/debate/agents/conservative.py` e `polaris/debate/agents/quality_of_life.py` — referência de estilo da subclasse + estrutura do system prompt.
- `polaris/debate/domain/snapshot.py` — `MarketAssumption`, `MarketAssumptions` (4 chaves: `cdi_yearly`, `selic_yearly`, `inflation_yearly`, `user_benchmark_pct_of_cdi`).
- `polaris/market/domain/catalog.py` — `KNOWN_KEYS` e `DEFAULT_VALUES` (referência das chaves esperadas, sem importar no agente).
- `tests/integration/debate/test_agent_conservative.py` e `tests/integration/debate/test_agent_quality_of_life.py` — referência de estrutura dos testes (mocks via `unittest.mock.patch`, fixture `llm_factory`, fixture `log_sink` com loguru sink).
- `tests/integration/debate/_factories.py` — `make_snapshot`, `make_history_meta`, `make_market_input` (cria snapshot com market populated/empty).
- `.specs/notes.md` — seção "Padrões reutilizáveis": **Mock LLM em testes de agente** (pattern consolidado pelas features 55/56) — usar `patch("polaris.debate.agents._base.structured_output", return_value=pyd_msg)` + `MagicMock` factory; **não** usar `respx`.

---

## Plano de Execução

2 grupos. **TDD aplica** — agente é unidade testável com LLM mockado.

- **Grupo 1 (sequencial):** testes do `InvestmentsAgent`. **Pausa para aprovação.**
- **Grupo 2 (sequencial após 1):** subclasse + system prompt + re-export.

**Ordem é sequencial** porque a infra `BaseAgent` já existe (feature 55); esta feature só adiciona uma subclasse fina.

**Dependências:** features 10, 14, 53, 54, 55, 66 todas `concluida`. `BaseAgent`, `AgentVisibility`, `Snapshot.market_assumptions`, `MarketRateRepository` precisam estar disponíveis.

---

### Grupo 1 — Testes (one agent)

**Tarefa:** Escrever testes antes da implementação. LLM **sempre mockado** via `patch("polaris.debate.agents._base.structured_output", ...)`.

1. Criar `tests/integration/debate/test_agent_investments.py`. Reusar helpers já consolidados:
   - `_valid_pyd(**overrides)` montando `PydanticAgentMessage` com `agent="investments"` por default.
   - `_r1(agent, **overrides)` e `_r2(agent, **overrides)` reusados (mesmo shape de Conservador/QoL).
   - Fixtures `llm_factory` (MagicMock retornando MagicMock chat) e `log_sink` (loguru `add(io.StringIO(), ...)`).
2. Testes:
   - `test_round_1_happy_path`: `make_snapshot()` (com market populated por default), visibility R1, mock retorna JSON válido (`stance="against"` + key_arguments contém comparativo concreto). Output `AgentMessage(agent=investments, round=1)`. `llm_factory.assert_called_once_with(role="agent_investments")`.
   - `test_round_2_includes_r1_and_two_r2`: visibility R2 com 3 mensagens R1 + 2 mensagens R2 (Conservador + QoL em `r2_partial_in_round`). Mock retorna pyd com `responds_to=[{"agent":"quality_of_life","argument_idx":0,"type":"refute"}]`. Asseverar que `request body` contém os `key_arguments` de todas as 5 mensagens (substring).
   - `test_market_assumptions_in_prompt`: `make_snapshot()` com market populated. Capturar `request body` e asseverar substring `cdi_yearly`, `selic_yearly`, `inflation_yearly`, `user_benchmark_pct_of_cdi` — todas as 4 chaves aparecem porque o snapshot é serializado como JSON no prompt.
   - `test_market_assumptions_empty_does_not_crash`: `make_snapshot(market_input=_MarketInput(rates=()))`. Mock retorna pyd válido com `confidence="medium"`. Output retornado sem exceção. (Não asseverar valor de confidence — o guard de degradação é responsabilidade do prompt; o agente apenas propaga o que o LLM devolveu, sujeito apenas a `apply_data_quality_guard`.)
   - `test_agent_field_overridden`: mock retorna `agent="conservative"`; output `agent=investments`; log `WARNING` mencionando `"agent override"`.
   - `test_round_field_overridden`: mock retorna `round=2`, visibility R1 → output `round=1`; log `WARNING` mencionando `"round override"`.
   - `test_confidence_downgraded_on_critical_caveat`: snapshot com caveat `cashflow_projection` (via `make_history_meta(months_of_history=1)`), mock `confidence="high"` → output `medium`.
   - `test_confidence_high_unchanged_when_only_market_caveat`: snapshot com caveat só em `market_assumptions` (`make_history_meta(has_market_rates=False)`); asseverar previamente que critical fields não estão nos caveats; mock `confidence="high"` → output `high` (guard só age em campos críticos).
   - `test_invalid_response_raises_wrapped_error`: side_effect que invoca `AgentMessageMapper.from_json({"stance":"wrong"})` → `AgentMessageInvalidError` propagada.
   - `test_prompt_is_ascii_english`: `assert all(ord(c) < 128 for c in InvestmentsAgent.system_prompt)`.
   - `test_prompt_mentions_market_keys`: substring assertions case-sensitive em `InvestmentsAgent.system_prompt`: `cdi_yearly`, `selic_yearly`, `inflation_yearly`, `user_benchmark_pct_of_cdi`.
   - `test_prompt_mentions_comparatives`: substring `years` AND (`%/year` OR `% per year`) em `InvestmentsAgent.system_prompt.lower()`.
   - `test_does_not_duplicate_logic`: `assert "decide" not in InvestmentsAgent.__dict__`; `issubclass(InvestmentsAgent, BaseAgent)`.
3. Padrão de mock — exemplo (alinhar com o pattern usado em `test_agent_quality_of_life.py`):
   ```python
   with patch("polaris.debate.agents._base.structured_output", return_value=pyd) as struct_mock:
       result = InvestmentsAgent(llm_factory=llm_factory).decide(
           snapshot=snapshot, visibility=visibility
       )
   user_content = struct_mock.call_args.args[2][1].content  # HumanMessage content
   ```
4. Rodar `.venv/bin/pytest tests/integration/debate/test_agent_investments.py -v`. Esperado: **vermelho** (módulo `polaris.debate.agents.investments` ainda não existe).

**Convenções obrigatórias:**

- LLM mockado via `patch` em `polaris.debate.agents._base.structured_output`. **Nunca** chama provider real. Não introduzir `respx` — o pattern consolidado é `patch`.
- Código em inglês.
- Sem comentários óbvios.

**Pausa para aprovação.** Não implementar produção neste grupo.

---

### Grupo 2 — InvestmentsAgent (one agent, sequencial após 1)

**Tarefa:** Subclass `InvestmentsAgent` com system prompt definitivo + re-export.

1. Criar `polaris/debate/agents/investments.py`:
   - Imports: `from typing import Any, Callable, ClassVar`; `BaseAgent` de `_base`; `AgentName` de `polaris.debate.domain.agent_message`.
   - `_INVESTMENTS_SYSTEM_PROMPT = """..."""` — string multiline em inglês ASCII-only. Conteúdo conforme spec, organizado em blocos (numerados):
     1. Role/objective: maximize the expected return on available capital.
     2. Inputs: snapshot (8 fields) + prior agent messages by round. Highlight `cashflow_projection.current_balance`, `market_assumptions.rates`, `decision_request`.
     3. Focus areas (4 signals from §6.2.3):
        - **Expected return on capital** — use `user_benchmark_pct_of_cdi` × `cdi_yearly` as the user's effective fixed-income rate.
        - **Macro scenario** — read `selic_yearly` and `inflation_yearly`.
        - **Future value of money** — compute `FV = PV × (1 + r)^n` for representative horizons (1, 3, 5 years).
        - **Relevant opportunities** — flag when `cdi_yearly > inflation_yearly + 5%` (real rates attractive).
     4. Delivery format: include in `key_arguments` at least one comparative in the form "R$ X today is approximately R$ Y in N years at Z%/year" (or `$X today ~ $Y in N years at Z%/year`).
     5. What you are NOT: not always against spending. Small expense vs. large `current_balance` → opportunity cost is negligible → may be `favorable`.
     6. Output rules: `AgentMessage` schema; `agent="investments"`; `round=<provided>`; `data_used` lists snapshot fields actually consulted (e.g., `current_balance`, `market_assumptions.cdi_yearly`); never empty; in R2/R3 fill `responds_to`; distinguish `conditional` vs. `need_info`; if `data_quality.has_market_rates` is false, do NOT use `confidence="high"`.
   - `class InvestmentsAgent(BaseAgent)`:
     - `agent_name: ClassVar[AgentName] = AgentName.investments`
     - `system_prompt: ClassVar[str] = _INVESTMENTS_SYSTEM_PROMPT`
     - `def __init__(self, *, llm_factory: Callable[..., Any]) -> None: super().__init__(llm_factory=llm_factory, log_role="agent_investments")`.
2. Atualizar `polaris/debate/__init__.py`:
   - Adicionar `from polaris.debate.agents.investments import InvestmentsAgent`.
   - Adicionar `"InvestmentsAgent"` em `__all__` (ordenado alfabeticamente).
3. Validar manualmente que `_INVESTMENTS_SYSTEM_PROMPT` é ASCII-only (já coberto pelo teste).
4. Rodar `.venv/bin/pytest tests/integration/debate -v` → **verde** (todos os agentes + snapshot tests passam).
5. Rodar `.venv/bin/pytest -q` (suite completa) — sem regressão.
6. Rodar `.venv/bin/ruff check polaris tests` → sem erros.
7. Rodar `.venv/bin/ruff format polaris tests` se houver mudanças de formatação.

**Convenções obrigatórias:**

- Prompt em inglês ASCII-only.
- Classe fina: só system prompt + delegação ao `BaseAgent`. **Sem duplicação** de lógica.
- Sem comentários óbvios. Sem docstrings em métodos triviais.

---

## Condição de Conclusão

- Todos os critérios de aceitação em `spec.md` satisfeitos.
- `.venv/bin/pytest tests/integration/debate -v` passa.
- `.venv/bin/pytest -q` (suite completa) passa.
- `.venv/bin/ruff check polaris tests migrations` passa.
- Atualizar `.specs/state.md`: feature 57 → `concluida`.
