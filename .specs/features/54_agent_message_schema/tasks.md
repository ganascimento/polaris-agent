# Tasks — Feature 54: agent_message_schema

## Antes de Começar

Ler antes de escrever qualquer código:

- `CLAUDE.md` — convenções gerais. Ler especificamente:
  - "Pydantic não é domínio" — schema Pydantic vive em `polaris/debate/schemas/`; entidade pura em `polaris/debate/domain/agent_message.py`. **Não fundir os dois.**
  - "Convenções de código" — Pydantic v2 obrigatório (`BaseModel`, `model_validator`, `ConfigDict(extra="forbid")`); nunca v1.
  - "Camadas — controller / service / domain / repository" — `apply_data_quality_guard` é domain service puro.
- `.specs/features/54_agent_message_schema/spec.md` — contrato e critérios.
- `.specs/prd.md` §6.4.1 (linhas 705–745 — schema completo + validações), §6.4.2 (746–766 — fonte das regras de R2/R3 obrigatórias), §5.6.4 (472–513 — campos sempre em inglês).
- `.specs/features/53_debate_snapshot/spec.md` — contexto: como `DataQuality` chega ao guard; quais caveats existem.
- `polaris/debate/domain/snapshot.py` (após feature 53) — para importar `DataQuality` no `confidence_guard`.
- `polaris/llm/structured.py` (ou equivalente, da feature 14) — entender como `with_structured_output(AgentMessage)` consome o schema; **não tocar** este código aqui.
- `polaris/db/enums.py` — convenção de naming dos enums (StrEnum em snake_case; valores idênticos aos literais que o LLM produz).
- `tests/integration/conftest.py` — fixtures.
- `.specs/notes.md` — seção "Padrões reutilizáveis"; especialmente Pydantic v2 idioms já consolidados em `polaris/schemas/alert_formatter.py`.

---

## Plano de Execução

3 grupos. **TDD aplica** — schema e mapper são funções puras 100% testáveis sem I/O.

- **Grupo 1 (sequencial):** testes do schema Pydantic + entity + mapper + confidence guard. **Pausa para aprovação.**
- **Grupo 2 (paralelo, 2 sub-grupos):** (2a) Pydantic schema + entidade domain + enums; (2b) mapper + confidence guard.
- **Grupo 3 (sequencial após 2):** re-exports + lint.

**Dependência cruzada com feature 53:** 54 importa `DataQuality` de `polaris/debate/domain/snapshot.py`. Se 53 ainda não estiver `concluida`, este módulo precisa estar disponível no branch (build-feature ordena pela cadeia de dependências).

---

### Grupo 1 — Testes (one agent)

**Tarefa:** Escrever testes antes da implementação para schema, entity, mapper, guard.

1. Criar `tests/integration/debate/test_agent_message_schema.py`:
   - `test_valid_message_round_1`: payload de exemplo §6.4.1 → `AgentMessage.model_validate(payload)` retorna instância sem erro.
   - `test_data_used_empty_rejected`: payload com `data_used=[]` → `ValidationError` com mensagem mencionando `"data_used"`.
   - `test_responds_to_required_in_round_2`: payload `round=2`, `responds_to=[]` → `ValidationError`.
   - `test_responds_to_required_in_round_3`: idem para R3.
   - `test_responds_to_optional_in_round_1`: payload `round=1`, `responds_to=[]` é aceito.
   - `test_conditional_requires_conditions`: `stance="conditional"`, `conditions=[]` → `ValidationError`.
   - `test_need_info_requires_missing_info`: `stance="need_info"`, `missing_info=[]` → `ValidationError`.
   - `test_conditions_forbidden_outside_conditional`: `stance="favorable"`, `conditions=["x"]` → `ValidationError`.
   - `test_extra_field_forbidden`: payload com `"random_extra": "x"` → `ValidationError`.
   - `test_key_arguments_bounds`: `key_arguments=[]` → `ValidationError`; lista com 6 items → `ValidationError`.
   - `test_responds_to_argument_idx_non_negative`: `argument_idx=-1` → `ValidationError`.
   - `test_invalid_stance_value`: `stance="random"` → `ValidationError`.
2. Criar `tests/integration/debate/test_agent_message_domain.py`:
   - `test_domain_is_frozen`: tentar mutar `msg.stance` → `FrozenInstanceError`.
   - `test_domain_helpers`: instâncias com diferentes stances → `is_high_confidence`, `cites_data`, `responds_to_refute`, `requires_user_input` retornam booleanos esperados.
   - `test_mapper_pydantic_to_domain`: round-trip Pydantic → domain → Pydantic preserva campos.
   - `test_mapper_to_json_round_trip`: `from_json(to_json(domain_msg)) == domain_msg`.
   - `test_mapper_invalid_payload_raises_wrapped_error`: `from_json({"stance": "wrong"})` levanta `AgentMessageInvalidError` (não `pydantic.ValidationError`); `errors` é `list[dict]` populado.
   - `test_to_json_is_json_serializable`: `json.dumps(mapper.to_json(domain_msg))` não levanta.
3. Criar `tests/integration/debate/test_confidence_guard.py`:
   - Helper `_dq(critical_caveats: list[str])` que monta `DataQuality` com caveats nos `field` solicitados.
   - `test_high_confidence_with_critical_caveat_downgrades`: caveat em `cashflow_projection`, `confidence=high` → output tem `confidence=medium`.
   - `test_high_confidence_with_market_caveat_unchanged`: caveat só em `market_assumptions`, `confidence=high` → output igual ao input (mesma instância).
   - `test_medium_confidence_unchanged`: `confidence=medium` + caveat crítico → identidade.
   - `test_no_caveats_unchanged`: `data_quality.caveats=()` → identidade.
   - `test_returns_new_instance_when_downgraded`: `output is not input` quando rebaixa; `output == input.replace(confidence=Confidence.medium)`.
4. Rodar `.venv/bin/pytest tests/integration/debate/test_agent_message_schema.py tests/integration/debate/test_agent_message_domain.py tests/integration/debate/test_confidence_guard.py -v`. Esperado: **vermelho**.

**Convenções obrigatórias:**

- Pydantic v2; sem v1.
- Testes não invocam LLM — schema só.
- Código em inglês; sem comentários óbvios.

**Pausa para aprovação.** Não implementar produção neste grupo.

---

### Grupo 2a — Pydantic schema + domain entity (one agent)

**Tarefa:** Schema Pydantic com validators + entidade frozen + enums.

1. Criar `polaris/debate/schemas/__init__.py` (vazio).
2. Criar `polaris/debate/schemas/agent_message.py`:
   - Imports: `from typing import Literal`, `from pydantic import BaseModel, ConfigDict, Field, model_validator`.
   - Aliases `Literal[...]` para `AgentName`, `Stance`, `Confidence`, `ResponseType`, `Round`.
   - `class RespondsTo(BaseModel)` com `model_config = ConfigDict(extra="forbid")`.
   - `class AgentMessage(BaseModel)` com 9 campos exatos. `model_config = ConfigDict(extra="forbid")`.
   - `@model_validator(mode="after") def _validate_invariants(self) -> AgentMessage:` aplicando todas as regras do spec. Use `raise ValueError("specific message")` que o Pydantic encapsula em `ValidationError`.
3. Criar `polaris/debate/domain/agent_message.py`:
   - Imports: `from dataclasses import dataclass`, `from enum import StrEnum`.
   - `class AgentName(StrEnum): conservative = "conservative"; quality_of_life = "quality_of_life"; investments = "investments"`.
   - `class Stance(StrEnum)`: `favorable`, `against`, `conditional`, `need_info`.
   - `class Confidence(StrEnum)`: `low`, `medium`, `high`.
   - `class ResponseType(StrEnum)`: `refute`, `complement`, `concede`.
   - `@dataclass(frozen=True) class RespondsToRef(agent: AgentName, argument_idx: int, type: ResponseType)`.
   - `@dataclass(frozen=True) class AgentMessage`: campos com tipos `tuple[str, ...]`, `tuple[RespondsToRef, ...]`. Defaults `()` onde aplicável (mas mantém-se a obrigatoriedade lógica via construtor explícito).
   - Métodos `is_high_confidence`, `cites_data`, `responds_to_refute`, `requires_user_input`.
4. Atualizar `polaris/debate/domain/exceptions.py` (já criado em 53) para incluir `class AgentMessageInvalidError(Exception)` com `errors: list[dict[str, Any]]`. `__init__(self, errors)` armazena e gera mensagem amigável (`"agent message invalid: " + first_error_summary`).

**Convenções obrigatórias:**

- Domain entity **não importa Pydantic**. Apenas stdlib + dataclasses.
- Schema Pydantic não importa domain entity (evita ciclo).
- Mapper (grupo 2b) é o ponto de costura.

---

### Grupo 2b — Mapper + confidence guard (one agent)

**Tarefa:** Mapper Pydantic ↔ domain ↔ JSON + domain service `apply_data_quality_guard`.

1. Modificar `polaris/debate/mapper.py` (já existe da feature 53; **adicionar** `AgentMessageMapper`, não substituir):
   - `class AgentMessageMapper`:
     - `@staticmethod to_domain(p: PydanticAgentMessage) -> DomainAgentMessage` — converte enums (`AgentName(p.agent)`), listas → tuplas, `RespondsTo` → `RespondsToRef`.
     - `@staticmethod to_pydantic(d: DomainAgentMessage) -> PydanticAgentMessage` — inverso. Tuplas → listas (Pydantic infere ok).
     - `@staticmethod to_json(d: DomainAgentMessage) -> dict[str, Any]` — `cls.to_pydantic(d).model_dump()`.
     - `@staticmethod from_json(payload: dict[str, Any]) -> DomainAgentMessage` — `try: pyd = PydanticAgentMessage.model_validate(payload); except ValidationError as e: raise AgentMessageInvalidError(errors=e.errors()) from e; return cls.to_domain(pyd)`.
2. Criar `polaris/debate/domain/services/confidence_guard.py`:
   - `_CRITICAL_FIELDS: frozenset[str] = frozenset({"cashflow_projection", "emergency_reserve"})`.
   - `def apply_data_quality_guard(message: AgentMessage, data_quality: DataQuality) -> AgentMessage:`
     - Se `message.confidence is not Confidence.high` → return message.
     - Se nenhum caveat com `caveat.field in _CRITICAL_FIELDS` → return message.
     - Else → `return dataclasses.replace(message, confidence=Confidence.medium)`.
   - Função pura, sem logging em path quente.

**Convenções obrigatórias:**

- Mapper concentra todas as conversões de tipo. Service e juiz **nunca** interagem com Pydantic direto.
- Confidence guard é puro; service que orquestra agentes (futura feature 58) chama o guard depois de validar a mensagem.

---

### Grupo 3 — Re-exports + lint (sequencial após 2)

**Tarefa:** Tornar a API da slice acessível e validar.

1. Atualizar `polaris/debate/__init__.py`:
   - Re-exportar: `AgentMessage` (domain), `AgentName`, `Stance`, `Confidence`, `ResponseType`, `RespondsToRef`, `AgentMessageMapper`, `AgentMessageInvalidError`, `apply_data_quality_guard`.
   - **Não** re-exportar a versão Pydantic — ela vive em `polaris.debate.schemas.agent_message` e é usada por agentes (55–57) ao chamar `with_structured_output(...)`.
2. Rodar `.venv/bin/pytest tests/integration/debate -v` → **verde**.
3. Rodar `.venv/bin/ruff check polaris tests` → sem erros.

**Convenções obrigatórias:**

- Schema Pydantic e entity domain têm **mesmos valores** de enum (sem drift). Teste de paridade explícito ajuda — opcional, mas recomendado: `assert {e.value for e in Stance} == set(get_args(StanceLiteral))`.

---

## Condição de Conclusão

- Todos os critérios de aceitação em `spec.md` satisfeitos.
- `.venv/bin/pytest tests/integration/debate -v` passa.
- `.venv/bin/ruff check polaris tests` passa.
- Atualizar `.specs/state.md`: feature 54 → `concluida`.
