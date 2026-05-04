# Feature 54 — agent_message_schema

## Objetivo

Definir o **schema fixo da mensagem estruturada de agente** ([PRD §6.4.1](../../prd.md#641-mensagem-estruturada-json-com-schema)) em Pydantic v2, junto com a entidade de domínio correspondente. Toda mensagem produzida por um agente LLM (Conservador, Qualidade de Vida, Investimentos) é validada contra este schema antes de ser aceita; texto livre não é permitido. As validações condicionais — `data_used` não-vazio, `responds_to` obrigatório em R2/R3, `conditions` em `conditional`, `missing_info` em `need_info`, `confidence` rebaixada por snapshot pobre — vivem aqui.

Esta feature entrega o **contrato de mensagem** consumido pelos agentes (55, 56, 57), pelo orquestrador de rodadas (58, 59, 60) e pelo juiz determinístico (63). Não inclui geração de mensagens (responsabilidade dos agentes) nem orquestração de rodadas.

---

## Referência nos Specs

- prd.md: §6.4.1 (Mensagem estruturada — JSON com schema, linhas 705–745); §6.4.2 (Ordem das rodadas — fonte das regras "responds_to obrigatório em R2/R3", linhas 746–766); §6.4.contrato (Contrato do snapshot — referência de `data_quality.caveats` que rebaixam `confidence`); §5.6.4 (Localização — campos sempre em inglês)
- schema.md: `debate_session.r1_messages` / `r2_messages` (JSON onde mensagens são serializadas); apenas leitura/escrita via mapper, nada novo aqui
- tools.md: nenhuma tool implementada; o schema é input do `with_structured_output` do LLM wrapper
- use_cases.md: §6 (covers stance `conditional` vs. `need_info`, mensagem malformada como caso degenerado)

---

## Arquivos Envolvidos

**Criar:**

- `polaris/debate/schemas/__init__.py` — vazio.
- `polaris/debate/schemas/agent_message.py` — Pydantic v2 schema usado na fronteira LLM:
  - Enums Pydantic (literais via `Literal[...]`):
    - `AgentName = Literal["conservative", "quality_of_life", "investments"]`
    - `Stance = Literal["favorable", "against", "conditional", "need_info"]`
    - `Confidence = Literal["low", "medium", "high"]`
    - `ResponseType = Literal["refute", "complement", "concede"]`
    - `Round = Literal[1, 2, 3]`
  - `class RespondsTo(BaseModel)`: `agent: AgentName`, `argument_idx: int = Field(..., ge=0)`, `type: ResponseType`. `model_config = ConfigDict(extra="forbid")`.
  - `class AgentMessage(BaseModel)`: campos exatos de §6.4.1 — `agent: AgentName`, `round: Round`, `stance: Stance`, `confidence: Confidence`, `key_arguments: list[str] = Field(..., min_length=1, max_length=5)`, `data_used: list[str] = Field(default_factory=list)`, `responds_to: list[RespondsTo] = Field(default_factory=list)`, `conditions: list[str] = Field(default_factory=list)`, `missing_info: list[str] = Field(default_factory=list)`. `model_config = ConfigDict(extra="forbid")`.
  - `@model_validator(mode="after")` `_validate_invariants(self) -> AgentMessage`:
    - `data_used` não-vazio (mensagem sem dado citado é descartada — guard contra overconfidence; §6.4.1).
    - Em `round in (2, 3)`, `responds_to` deve ter ≥ 1 entry. Levanta `ValueError("responds_to is required in round {round}")`.
    - Em `stance == "conditional"`, `conditions` deve ter ≥ 1 entry.
    - Em `stance == "need_info"`, `missing_info` deve ter ≥ 1 entry.
    - Quando `stance != "need_info"`, `missing_info` pode ser vazio (não obrigatório).
    - Quando `stance != "conditional"`, `conditions` deve ser **vazio** (`[]`); preencher fora de `conditional` é rejeitado.
- `polaris/debate/domain/agent_message.py` — entidade de domínio (frozen dataclass) consumida por service/juiz:
  - `AgentName`, `Stance`, `Confidence`, `ResponseType` redefinidos como `enum.StrEnum` (mesmo conjunto de valores em snake_case; identicos aos literais Pydantic).
  - `@dataclass(frozen=True) class RespondsToRef(agent: AgentName, argument_idx: int, type: ResponseType)`.
  - `@dataclass(frozen=True) class AgentMessage`: mesmos campos da Pydantic, mas com tipos puros (tuplas em vez de listas, `AgentName`/`Stance`/`Confidence` como `StrEnum`). Métodos:
    - `is_high_confidence(self) -> bool` — `self.confidence is Confidence.high`.
    - `cites_data(self) -> bool` — `len(self.data_used) > 0`.
    - `responds_to_refute(self) -> bool` — `any(r.type is ResponseType.refute for r in self.responds_to)`.
    - `requires_user_input(self) -> bool` — `self.stance is Stance.need_info`.
- `polaris/debate/domain/services/confidence_guard.py` — domain service puro:
  - `apply_data_quality_guard(message: AgentMessage, data_quality: DataQuality) -> AgentMessage` — quando `data_quality.caveats` contém qualquer caveat marcado como **crítico** (`field in {"cashflow_projection", "emergency_reserve"}`) e `message.confidence is Confidence.high`, retorna nova instância com `confidence` rebaixado para `Confidence.medium` (§6.4.1: "snapshot pobre não pode gerar `confidence = high`"). Caso contrário, retorna a mensagem inalterada.
  - Função pura: sem I/O, sem LLM.
- `polaris/debate/mapper.py` — adicionar `AgentMessageMapper`:
  - `to_domain(pydantic_msg: AgentMessage[pydantic]) -> AgentMessage[domain]` — converte Pydantic → frozen dataclass (mapeia `Literal` → `StrEnum`, listas → tuplas).
  - `to_pydantic(domain_msg: AgentMessage[domain]) -> AgentMessage[pydantic]` — inverso (para serialização e re-validação).
  - `to_json(domain_msg) -> dict[str, Any]` — usa `to_pydantic(...).model_dump()`.
  - `from_json(payload: dict[str, Any]) -> AgentMessage[domain]` — usa `AgentMessage[pydantic].model_validate(payload)` então `to_domain(...)`. `ValidationError` é convertida para `AgentMessageInvalidError` com `errors()` agregado em string.
- `polaris/debate/domain/exceptions.py` — adicionar:
  - `class AgentMessageInvalidError(Exception)` — campo `errors: list[dict[str, Any]]` com erros do Pydantic (preserva contexto para o orquestrador decidir retry).
- `tests/integration/debate/test_agent_message_schema.py` — Pydantic schema validation.
- `tests/integration/debate/test_agent_message_domain.py` — entity behavior + confidence guard + mapper round-trip.

**Modificar:**

- `polaris/debate/__init__.py` — re-exportar `AgentMessage` (domain), `Stance`, `Confidence`, `AgentName`, `RespondsToRef`, `apply_data_quality_guard`, `AgentMessageMapper`, `AgentMessageInvalidError`.

---

## Critérios de Aceitação

**Pydantic schema (LLM boundary):**

- [ ] `AgentMessage` (Pydantic) tem **exatamente** os 9 campos de §6.4.1: `agent`, `round`, `stance`, `confidence`, `key_arguments`, `data_used`, `responds_to`, `conditions`, `missing_info`. Nenhum a mais nem a menos. `extra="forbid"` rejeita campos desconhecidos.
- [ ] `agent` aceita só `"conservative" | "quality_of_life" | "investments"` (typed via `Literal[...]`).
- [ ] `round` aceita só `1 | 2 | 3`.
- [ ] `stance` aceita só `"favorable" | "against" | "conditional" | "need_info"`.
- [ ] `confidence` aceita só `"low" | "medium" | "high"`.
- [ ] `key_arguments` exige `min_length=1` e `max_length=5`. 0 itens ou 6+ itens → `ValidationError`.
- [ ] `data_used` vazio (`[]`) → `ValidationError("data_used must not be empty")`.
- [ ] `round=2` ou `round=3` com `responds_to=[]` → `ValidationError("responds_to is required in round 2/3")`.
- [ ] `stance="conditional"` com `conditions=[]` → `ValidationError`.
- [ ] `stance="need_info"` com `missing_info=[]` → `ValidationError`.
- [ ] `stance="favorable"` com `conditions=["x"]` (não-vazio fora de conditional) → `ValidationError("conditions must be empty unless stance is conditional")`.
- [ ] `RespondsTo.argument_idx >= 0` enforced; `argument_idx=-1` → `ValidationError`.
- [ ] `AgentMessage` aceita JSON exato do exemplo em §6.4.1 sem warnings.

**Entidade de domínio (consumível por service/juiz):**

- [ ] `polaris/debate/domain/agent_message.py::AgentMessage` é `@dataclass(frozen=True)`. Coleções internas são `tuple[...]`.
- [ ] Enums (`AgentName`, `Stance`, `Confidence`, `ResponseType`) são `StrEnum` com valores idênticos aos literais Pydantic. Conversão Pydantic ↔ domínio é direta.
- [ ] Métodos `is_high_confidence`, `cites_data`, `responds_to_refute`, `requires_user_input` retornam `bool` corretos para os casos óbvios.
- [ ] **Não importa** `polaris.db`, `sqlalchemy`, `langchain`, `polaris.llm`. Pode importar `pydantic` apenas no mapper, não na entidade pura.

**Mapper (Pydantic ↔ domain ↔ JSON):**

- [ ] `AgentMessageMapper.to_domain(p)` retorna entidade frozen com mesmos valores (`Literal` resolve para `StrEnum`, listas para tuplas).
- [ ] `AgentMessageMapper.to_pydantic(AgentMessageMapper.to_domain(p)) == p` (round-trip preserva igualdade Pydantic).
- [ ] `AgentMessageMapper.from_json(valid_dict)` retorna entidade domain.
- [ ] `AgentMessageMapper.from_json({"stance": "wrong", ...})` levanta `AgentMessageInvalidError` com `errors` populado contendo location e message. **Não levanta `pydantic.ValidationError` puro** — sempre embrulha.
- [ ] `AgentMessageMapper.to_json(domain_msg)` produz dict JSON-serializável (sem objects custom restantes); `json.dumps(payload)` não falha.

**Confidence guard (domain service):**

- [ ] `apply_data_quality_guard(msg, data_quality)` retorna **nova instância** quando rebaixa `confidence`; instância original imutável.
- [ ] Quando `data_quality.caveats` contém `("cashflow_projection", _)` ou `("emergency_reserve", _)` e `msg.confidence is Confidence.high`, output tem `confidence is Confidence.medium`. Outros campos byte-a-byte iguais.
- [ ] Quando o caveat é apenas `("market_assumptions", "missing_rates")`, `confidence high` **não** é rebaixado (não é caveat crítico — só Investimentos é afetado, decisão é do agente, não do guard).
- [ ] Quando `msg.confidence is Confidence.medium` ou `Confidence.low`, função é **identidade** (retorna a mesma instância, não nova).
- [ ] Função pura: sem I/O, sem mutação, sem logging em path quente.

**Testes:**

- [ ] `tests/integration/debate/test_agent_message_schema.py` cobre:
  - JSON exato do exemplo §6.4.1 → valida ok.
  - Cada validação de invariante condicional (matriz: round × stance × campos obrigatórios/proibidos) — 1 teste por regra.
  - `extra="forbid"` rejeita campo desconhecido.
- [ ] `tests/integration/debate/test_agent_message_domain.py` cobre:
  - Round-trip Pydantic ↔ domain.
  - `from_json` em payload inválido → `AgentMessageInvalidError`.
  - `apply_data_quality_guard`: 4+ cenários (caveat crítico + high; caveat não-crítico + high; caveat crítico + medium; sem caveat + high).
  - Imutabilidade da entidade: tentar mutar campo de `AgentMessage` levanta `dataclasses.FrozenInstanceError`.
- [ ] **Sem testes de LLM** nesta feature — schema só. `respx` não é necessário.

---

## Fora do Escopo

- System prompts dos agentes — features 55, 56, 57.
- Chamada LLM com `with_structured_output(AgentMessage)` — features 55, 56, 57 fazem essa chamada usando este schema como argumento.
- Validação **semântica** de `responds_to` (verificar que o agente realmente refuta o argumento citado, não só menciona) — fora do MVP por decisão explícita do PRD §6.4.1.
- Validação **estrutural** de `responds_to` (verificar que `agent` + `argument_idx` apontam pra mensagem existente) — feature do orquestrador (58/59); aqui só validamos formato.
- Snapshot e `data_quality` — feature 53.
- Juiz determinístico (descarta mensagens sem `data_used`) — feature 63. Aqui o schema já garante `data_used` não-vazio na entrada; o juiz lida com mensagens descartadas vindas de outras fontes (timeout, malformed retry).
- Persistência das mensagens em `debate_session.r1_messages`/`r2_messages` — features 58, 59 fazem via `AgentMessageMapper.to_json`.
