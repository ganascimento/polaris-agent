# Tasks — Feature 55: agent_conservative

## Antes de Começar

Ler antes de escrever qualquer código:

- `CLAUDE.md` — convenções gerais. Ler especificamente:
  - "Convenções de código" — código em inglês, prompts em inglês (§5.6.4 do PRD); Pydantic v2 só na fronteira; logs em inglês.
  - "LLM" — toda chamada passa pelo wrapper que respeita budget gate + registra em `llm_usage`. **Nunca** chamar provider direto.
  - "Layout interno de uma slice" — `polaris/debate/agents/` é módulo interno da slice (não confundir com `polaris/debate/domain/services/`); agentes são orquestradores LLM, não domain services.
- `.specs/features/55_agent_conservative/spec.md` — contrato e critérios.
- `.specs/features/53_debate_snapshot/spec.md` e `54_agent_message_schema/spec.md` — entregáveis upstream consumidos aqui.
- `.specs/prd.md` §6.1 (linhas 581–588), §6.2.1 (591–603), §6.4.1 (705–745), §6.4.2 (746–766), §6.4.3 (767–776), §6.4.6 (799–809), §5.6.4 (472–513 — convenção de inglês).
- `polaris/debate/domain/snapshot.py` (após 53) — tipos do snapshot consumidos.
- `polaris/debate/domain/agent_message.py` + `polaris/debate/schemas/agent_message.py` (após 54) — entity + Pydantic schema.
- `polaris/debate/mapper.py` (após 54) — `AgentMessageMapper`.
- `polaris/debate/domain/services/confidence_guard.py` (após 54) — `apply_data_quality_guard`.
- `polaris/llm/__init__.py` e wrapper (feature 14) — entender como obter `BaseChatModel` configurado com structured output e budget gate. Procurar funções como `get_llm(role: str)` ou `with_structured_output_retry(...)`. **Reusar — não bypassar.**
- `polaris/llm/usage.py` (ou módulo equivalente, feature 12) — confirmar como `function_role` é registrado.
- `tests/integration/conftest.py` — fixtures `integration_db_session` + helper de mock LLM via `respx` strict (feature 14 já estabeleceu padrão).
- `.specs/notes.md` — seção "Padrões reutilizáveis": padrão de mock LLM via `respx` strict, redação de tokens em logs, padrão de retry do structured output.

---

## Plano de Execução

3 grupos. **TDD aplica** — agente é unidade testável com LLM mockado via `respx` strict.

- **Grupo 1 (sequencial):** testes do agente com `respx` strict. **Pausa para aprovação.**
- **Grupo 2 (sequencial após 1):** `BaseAgent` + `AgentVisibility` + helpers de prompt.
- **Grupo 3 (sequencial após 2):** `ConservativeAgent` (system prompt + subclass).

**Ordem é sequencial** porque `BaseAgent` define o contrato que `ConservativeAgent` apenas instancia.

**Dependências:** features 10, 14, 53, 54 todas `concluida` antes de iniciar. `polaris/debate/domain/snapshot.py`, `polaris/debate/domain/agent_message.py`, `polaris/debate/schemas/agent_message.py`, `polaris/debate/mapper.py::AgentMessageMapper`, `apply_data_quality_guard` precisam estar disponíveis.

---

### Grupo 1 — Testes (one agent)

**Tarefa:** Escrever testes antes da implementação. LLM **sempre mockado** via `respx` strict.

1. Criar `tests/integration/debate/test_agent_conservative.py`:
   - Importar `respx`, `httpx`, `ConservativeAgent`, `AgentVisibility`, `Snapshot`, helpers do snapshot.
   - Helper local `_make_snapshot(*, with_critical_caveat: bool = False, with_market_only_caveat: bool = False) -> Snapshot` que monta um `Snapshot` válido a partir do builder (input fixos).
   - Helper local `_mock_llm_response(json_payload: dict, *, route: respx.Route) -> None` que registra a resposta esperada conforme o provider configurado em test env (default: Anthropic; verificar config de test).
2. Testes:
   - `test_round_1_happy_path`: snapshot rico, mock retorna JSON válido (Pydantic-conformant) → agent retorna `AgentMessage(agent=conservative, round=1, stance=favorable, ...)`. `respx` afirma 1 chamada.
   - `test_round_2_includes_r1_messages_in_prompt`: visibility R2 com 3 mensagens R1; mock retorna JSON; afirma que o `request.content` capturado por respx contém os `key_arguments` das 3 mensagens R1 (substring check).
   - `test_round_2_partial_r2_visible`: visibility R2 com 1 mensagem R2 já produzida (QoL); request body contém os argumentos dessa mensagem.
   - `test_agent_field_overridden`: mock retorna `"agent": "quality_of_life"`; output final tem `agent=Conservative`. Capturar logs via `loguru` sink (`caplog`-like) e afirmar `WARNING` mencionando `"agent override"`.
   - `test_round_field_overridden`: idem para `round`.
   - `test_confidence_downgraded_on_critical_caveat`: snapshot com `data_quality.caveats=(("cashflow_projection","less_than_3_months_history"),)`; mock retorna `confidence="high"`; output `confidence=medium`.
   - `test_confidence_high_unchanged_when_only_market_caveat`: caveat só em `market_assumptions`; mock retorna `high` → output `high`.
   - `test_invalid_response_raises_wrapped_error`: mock retorna JSON com `data_used=[]`; agent.decide() levanta `AgentMessageInvalidError`.
   - `test_logs_to_llm_usage_with_correct_role`: chamada bem-sucedida, query em `llm_usage` retorna ≥ 1 linha com `function_role="agent_conservative"` e `output_tokens > 0`.
   - `test_strict_mode_fails_on_unmocked_call`: setup negativo — não registrar mock; chamar agent → `respx` levanta erro de chamada não mockada (verifica strict mode ativo).
3. Setup `respx` em **strict mode**: `respx_mock = respx.mock(assert_all_called=True, assert_all_mocked=True)` no fixture; aplicar via `@respx_mock.mock` decorator ou `with respx_mock:` block.
4. Rodar `.venv/bin/pytest tests/integration/debate/test_agent_conservative.py -v`. Esperado: **vermelho**.

**Convenções obrigatórias:**

- LLM **nunca** é chamado de verdade. `respx` strict garante isso.
- Test env vars: `LLM_PROVIDER`, `LLM_MODEL`, `LLM_API_KEY` configurados pelo `integration_db_session` fixture (já estabelecido em features anteriores). Se não houver, criar fixture local que os define para um provider testável.
- Código em inglês.

**Pausa para aprovação.** Não implementar produção neste grupo.

---

### Grupo 2 — BaseAgent + visibility (one agent, sequencial após 1)

**Tarefa:** Implementar a base reusável (`BaseAgent`, `AgentVisibility`, helpers de prompt).

1. Criar `polaris/debate/agents/__init__.py` (vazio).
2. Criar `polaris/debate/agents/_base.py`:
   - `from __future__ import annotations`; imports de stdlib (`abc`, `dataclasses`, `typing.Callable`, `Literal`).
   - `@dataclass(frozen=True) class AgentVisibility`:
     - Campos: `round: Literal[1, 2, 3]`, `r1_messages: tuple[AgentMessage, ...] = ()`, `r2_messages: tuple[AgentMessage, ...] = ()`, `r2_partial_in_round: tuple[AgentMessage, ...] = ()`.
     - `__post_init__` valida invariantes: `round=2` exige `len(r1_messages) >= 1`; `round=3` exige `len(r2_messages) >= 1`. Levanta `ValueError`.
   - `class BaseAgent(ABC)`:
     - `agent_name: AgentName` (class-level attribute na subclasse).
     - `system_prompt: str` (class-level attribute na subclasse).
     - `def __init__(self, *, llm_factory, log_role: str)` — guarda atributos.
     - `def decide(self, *, snapshot: Snapshot, visibility: AgentVisibility, deadline_s: float = 25.0) -> AgentMessage`:
       1. `prompt_user = self._format_user_prompt(snapshot, visibility)`.
       2. `llm = self.llm_factory(role=self.log_role)` — wrapper retorna `BaseChatModel` já com budget gate + structured-output retry.
       3. `pyd_msg = llm.with_structured_output(PydanticAgentMessage, deadline_s=deadline_s).invoke([SystemMessage(self.system_prompt), HumanMessage(prompt_user)])`.
       4. `domain_msg = AgentMessageMapper.to_domain(pyd_msg)`.
       5. Apply overrides: se `domain_msg.agent != self.agent_name`, log `logger.warning("agent override applied", llm_returned=domain_msg.agent.value, expected=self.agent_name.value)` e `domain_msg = dataclasses.replace(domain_msg, agent=self.agent_name)`. Idem para `round`.
       6. `domain_msg = apply_data_quality_guard(domain_msg, snapshot.data_quality)`.
       7. Return `domain_msg`.
     - `_format_user_prompt(self, snapshot, visibility) -> str`:
       - Bloco 1: snapshot serializado via `SnapshotMapper.to_json` + `json.dumps(indent=2)` — fonte de fatos.
       - Bloco 2: visibilidade conforme `visibility.round`:
         - R1: `"<no prior messages>"`.
         - R2: bloco com cabeçalho `"# Round 1 messages"` + JSON dump das 3 mensagens R1; bloco `"# Round 2 messages so far"` + JSON dump de `r2_partial_in_round` (vazio se Conservador é o primeiro).
         - R3: idem + bloco R3 parcial.
       - Bloco 3: instrução `"Respond using the AgentMessage schema. Set agent='conservative', round=<visibility.round>."` (texto inline em inglês).
3. Logger via `loguru`. Sem PII/tokens nos logs (redação já feita pela feature 05). Roles usados: `"agent_conservative"`, `"agent_quality_of_life"`, `"agent_investments"` — feature define só o seu (`"agent_conservative"` aqui).

**Convenções obrigatórias:**

- Código em inglês, prompts em inglês.
- Sem comentários óbvios.
- Não capturar exceção de timeout/validation — propagar.
- LLM via wrapper apenas.

---

### Grupo 3 — ConservativeAgent (one agent, sequencial após 2)

**Tarefa:** Subclass `ConservativeAgent` com system prompt definitivo.

1. Criar `polaris/debate/agents/conservative.py`:
   - Imports: `BaseAgent` de `_base`, `AgentName` de `polaris.debate.domain.agent_message`.
   - `_CONSERVATIVE_SYSTEM_PROMPT = """..."""` — string multiline em inglês ASCII-only. Conteúdo conforme spec:
     1. Role / objective: minimize financial risk and preserve stability.
     2. Inputs you have: a financial snapshot (8 fields) + prior agent messages depending on round visibility.
     3. What you focus on: arrears risk; emergency reserve; revolving credit / interest; spending volatility.
     4. What you are NOT: not an agent that always blocks. Approve when financial health is solid and personal spending is low.
     5. Output rules: respond with `AgentMessage` JSON; `agent="conservative"`; `round=<provided>`; `data_used` lists snapshot fields actually consulted (e.g., `current_balance`, `coverage_months`); `data_used` MUST NOT be empty; in R2/R3 fill `responds_to`; use `conditional` when condition is checkable from snapshot, `need_info` when user input is required; `confidence` cannot be `high` if data_quality has critical caveats.
   - `class ConservativeAgent(BaseAgent)`:
     - `agent_name: ClassVar[AgentName] = AgentName.conservative`
     - `system_prompt: ClassVar[str] = _CONSERVATIVE_SYSTEM_PROMPT`
     - `def __init__(self, *, llm_factory): super().__init__(llm_factory=llm_factory, log_role="agent_conservative")`.
2. Atualizar `polaris/debate/__init__.py`:
   - Re-exportar `BaseAgent`, `AgentVisibility`, `ConservativeAgent`.
3. Validar: `assert all(ord(c) < 128 for c in _CONSERVATIVE_SYSTEM_PROMPT)` em um teste de smoke (adicionar a `test_agent_conservative.py::test_prompt_is_ascii_english`).
4. Rodar `.venv/bin/pytest tests/integration/debate -v` → **verde**.
5. Rodar `.venv/bin/ruff check polaris tests` → sem erros.

**Convenções obrigatórias:**

- Prompt em inglês ASCII-only.
- `ConservativeAgent` é fina — só system prompt + delegação para `BaseAgent`. Toda lógica vive em `BaseAgent`.
- Não duplicar invariantes do schema no prompt (o schema rejeita; o prompt apenas instrui o melhor caminho).

---

## Condição de Conclusão

- Todos os critérios de aceitação em `spec.md` satisfeitos.
- `.venv/bin/pytest tests/integration/debate -v` passa.
- `.venv/bin/ruff check polaris tests` passa.
- Atualizar `.specs/state.md`: feature 55 → `concluida`.
