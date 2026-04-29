# Feature 38 — tools_analysis

## Objetivo

Entregar o **grupo `analysis`** de tools — o que dispara o **debate multi-agente** (PRD §6) via chat. É a ponte entre o orquestrador (feature 33) e o subsistema de debate (bloco 1.7). Cobre PRD §9.4 ("Quero comprar um notebook de R$ 8.000 em 12x. Posso?") — usuário pergunta sobre uma decisão financeira, orquestrador roteia pra `route_to_analysis`, esta feature dispara o protocolo R1+R2(+R3) via LangGraph e retorna o veredito formatado.

Tools entregues (alinhadas com tools.md §6.5):

| Tool                    | Tipo  | Função                                                                                                               |
| ----------------------- | ----- | -------------------------------------------------------------------------------------------------------------------- |
| `evaluate_purchase`     | write (custa LLM, ~7-10 chamadas) | Dispara debate sobre uma compra: `description`, `total_value`, `installments=1`, `intent` (opcional). Retorna recomendação multi-agente sintetizada |
| `evaluate_decision`     | write (custa LLM) | Variante genérica para decisões abertas (não-compra): `decision_request` em texto livre + `value` opcional       |
| `get_recent_decisions`  | read  | Histórico de debates avaliados (`debate_session` com `status=completed`); `limit`, filtro por `recommendation`         |

**Importante — dependência cross-block:** state.md cita `38 → 65` — feature 38 depende do **debate inteiro pronto** (até feature 65 inclusive: `debate_timeouts`). Razão: `evaluate_purchase` retorna o veredito final formatado; não pode existir como stub porque o veredito **é** o retorno principal da tool. Sem o motor de debate (features 53-65), a tool 38 não tem o que retornar.

A feature **não modifica** o protocolo de debate — esse é construído ao longo das features 53-65. A feature 38 entrega:

1. **Tools** (`evaluate_purchase`, `evaluate_decision`, `get_recent_decisions`) com schemas Pydantic v2.
2. **Wrapper sobre `DebateService`** (entregue por features 58-65 — esta feature 38 só consome a fronteira pública: `start_debate(snapshot_inputs)` ou similar).
3. **Conversão entre input do usuário (descrição em texto) → snapshot** — chamando `DebateSnapshotBuilder` da feature 53 com `decision_request` populado a partir dos args.
4. **Tratamento de pausa por `need_info`** (PRD §6.4.5). Quando o debate pausa esperando resposta do usuário, a tool retorna `Result.from_ok({"status": "paused", "question": "...", "debate_id": "..."})` E grava `state=awaiting_debate_answer` em `conversation_session`. O orquestrador (feature 33) detecta o estado, devolve a pergunta ao usuário; a próxima mensagem do usuário **NÃO** entra pelo `run_orchestrator` (feature 33 já discriminou esse estado e roteia pro `debate_resume_handler` do bloco 1.7).
5. **Tratamento de timeout / budget** — captura `DebateTimeoutError` da feature 65 → `Result.from_fail(internal, "debate timed out", retry_hint="try again")`; captura `BudgetExceededError` → propaga (orquestrador formata mensagem amigável).

Decisões deliberadas:

- **`evaluate_purchase` é write porque custa LLM** (tools.md §1.5). Não exige `confirm` — debate é só análise; nada é persistido no domínio do usuário (templates, transações). O que é persistido é a `debate_session` em si (auditoria), via repos do bloco 1.7.
- **Argumentos mínimos de `evaluate_purchase`:** `description: str`, `total_value: Decimal`, `installments: int = 1`, `intent: str | None = None`. Validação Pydantic. `total_value > 0`; `installments >= 1`. `intent` é texto livre — "celular novo, o atual quebrou".
- **`evaluate_decision` aceita prosa**: `decision_request: str` + `value: Decimal | None`. Feature 53 (snapshot) trata o `decision_request` como string opaca e popula `snapshot.decision_request`. Sem categorização interna.
- **Estrutura de retorno do veredito** (após R3 + juiz + formatter — features 63 + 64 entregam):
  ```python
  {
      "status": "completed",
      "recommendation": "favorable" | "against" | "conditional",
      "confidence": "low" | "medium" | "high",
      "rationale": "<texto formatado em prosa>",
      "weights_applied": {"conservative": 0.45, "quality_of_life": 0.25, "investments": 0.30},
      "caveats": ["..."],
      "arguments_by_agent": {"conservative": [...], "quality_of_life": [...], "investments": [...]},
      "data_cited": [...],
      "debate_id": "<uuid>",
  }
  ```
  Esta feature 38 **não constrói** essa estrutura; ela **chama** `DebateService.run_debate(snapshot_inputs)` e propaga o retorno. A estrutura final é produzida pelo juiz determinístico (feature 63) + formatter (feature 64).
- **`get_recent_decisions`** lê `debate_session` com `status=completed`. Filtros: `limit` (default 10), `recommendation` (favorable/against/conditional). Retorno: lista de `{debate_id, completed_at, decision_request, recommendation, confidence}`.
- **Sem persistir `intent`** — fica embutido no `decision_request` ao montar o snapshot. `intent` no input é só um campo amigável que o LLM (Turno 2) preenche; internamente vira parte da string de `decision_request`.
- **Concorrência: 1 debate ativo por usuário.** Antes de iniciar, verifica `debate_session` com `status=paused_awaiting_user` para o `telegram_user_id`. Se houver, marca o anterior como `abandoned` (PRD §5.6.5 invariante "ao pausar um novo debate com outro pendente, o anterior vira abandoned"). Mensagem informativa no log; retorno do `evaluate_*` não muda.
- **Tools são `write` mas NÃO destrutivas** — sem `confirm`. Trade-off: o LLM pode disparar debate desnecessariamente (caro). Mitigação: orquestrador (feature 33) classifica intenção; só roteia pra `route_to_analysis` quando o LLM Turno 1 entende como decisão importante. Se virar problema (debates triviais), aterrissa heurística no Turno 1 ou prompt engineering.
- **`get_recent_decisions` é read.** Sem custo de LLM (puro SQL).
- **`telegram_user_id` é injetado via `ToolContext`** — o registry da feature 33 chama `get_tools(context)` por turno, e `context.telegram_user_id` é a fonte canônica para `evaluate_purchase`, `evaluate_decision` e `get_recent_decisions`. O UID **não** entra no schema Pydantic exposto ao LLM e não usa global/thread-local.
- **Locale** propaga via `LocaleConfigService.current_static()` para o formatter (feature 64) — mesmo mecanismo do orquestrador.

Esta feature **não** entrega: `DebateService` (features 58-65), snapshot builder (feature 53), agentes (55-57), juiz (63), formatter (64), checkpointer (62), persistência completa (65 fecha). Entrega só as **3 tools** que são contratos finos sobre esses módulos do bloco 1.7.

**Atenção à ordem de implementação:** state.md indica `38 → 65`; ou seja, **esta feature só pode ser implementada depois que o bloco 1.7 inteiro estiver concluído**. O `/build-feature` vai picar feature 38 só quando 65 estiver `concluida`. Esta spec descreve **o contrato esperado**; testes de integration provavelmente requerem mocks até o bloco 1.7 desbloquear.

---

## Referência nos Specs

- CLAUDE.md: "Em `polaris/tools/`: 1 arquivo por grupo"; "Pydantic v2"; "DDD — controllers chamam services"
- prd.md: [§5.5 Crítica de decisões financeiras](../../prd.md#55-crítica-de-decisões-financeiras); [§6 Arquitetura dos agentes](../../prd.md#6-arquitetura-dos-agentes); [§6.4 Protocolo de debate](../../prd.md#64-protocolo-de-debate); [§6.4.5 Pergunta ao usuário entre rodadas](../../prd.md#645-pergunta-ao-usuário-entre-rodadas); [§9.4 Avaliação de compra](../../prd.md#94-avaliação-de-compra--debate-multi-agente)
- tools.md: [§6.5 Grupo `analysis`](../../tools.md#65-grupo-analysis) — `evaluate_purchase`, `evaluate_decision`, `get_recent_decisions`
- schema.md: [`debate_session`](../../schema.md#debate_session); invariante "no máximo uma `debate_session` com `status = paused_awaiting_user` por `telegram_user_id`"; [`conversation_session.state = awaiting_debate_answer`](../../schema.md#conversation_session)
- use_cases.md: §6 (todos os cenários de decisão importante passam por esta feature)

---

## Arquivos Envolvidos

**Modificar:**

- `polaris/tools/analysis.py`:
  - Substituir stub; popular com 3 tools
  - Implementar `get_tools(context: ToolContext | None = None)`; levantar erro interno controlado se `context is None` (o dispatcher da feature 33 sempre passa contexto)
  - Manter `register_group(...)`

**Criar:**

- `polaris/tools/_schemas/analysis.py`:
  - `class EvaluatePurchaseInput(BaseModel)`: `description: str (min_length=3)`, `total_value: Decimal (gt=0)`, `installments: int = Field(default=1, ge=1, le=120)`, `intent: str | None = None`
  - `class EvaluateDecisionInput(BaseModel)`: `decision_request: str (min_length=10)`, `value: Decimal | None = Field(default=None, ge=0)`
  - `class GetRecentDecisionsInput(BaseModel)`: `limit: int = Field(default=10, ge=1, le=50)`, `recommendation: Literal["favorable", "against", "conditional"] | None = None`
- `tests/unit/tools/test_analysis_schemas.py`
- `tests/integration/tools/test_tools_analysis.py` — usa **mocks** completos do `DebateService` (features 53-65 ainda não estão prontas quando esta feature é descrita); quando o bloco 1.7 chegar, esses mocks viram chamadas reais

**Não modificar:**

- Schema do banco — `debate_session` já existe (feature 03); preenchimento por features 58-65
- Slices `polaris/debate/` ainda não existem (vazio até bloco 1.7)
- `polaris/tools/{expenses,cards,forecasts,alerts,system}.py` — disjunto

---

## Critérios de Aceitação

**Schemas Pydantic**

- [ ] `extra="forbid"` em todos
- [ ] `EvaluatePurchaseInput.total_value > 0`
- [ ] `EvaluatePurchaseInput.installments` ∈ [1, 120]
- [ ] `EvaluatePurchaseInput.description` strip + min_length 3
- [ ] `EvaluateDecisionInput.decision_request` min_length 10
- [ ] `GetRecentDecisionsInput.recommendation` valida enum

**Tools — `evaluate_purchase`**

- [ ] Args válidos → constrói `decision_request` string como `"Buy {description} for {total_value} BRL in {installments}x{; intent: {intent}}"` (English; LLM internal)
- [ ] Chama `DebateService(session).run_debate(uid=..., decision_request=...)` (interface da feature 65)
- [ ] **Caminho feliz:** retorna `Result.from_ok({"status": "completed", "recommendation": ..., "confidence": ..., "rationale": ..., ...})`
- [ ] **Pausa por `need_info`:** retorna `Result.from_ok({"status": "paused", "question": "...", "debate_id": "..."})`; orquestrador (feature 33) detecta e retorna a `question` ao usuário
- [ ] **Timeout** (`DebateTimeoutError`): `Result.from_fail(internal, "debate timed out (150s deadline)", retry_hint="try again later")`
- [ ] **Budget exceeded:** propaga `BudgetExceededError` (orquestrador da feature 33 formata)
- [ ] **Debate paralelo pendente** (já existe `paused_awaiting_user` para o uid): marca anterior como `abandoned` antes de iniciar novo. Log warning
- [ ] Persiste tudo via `DebateService` — esta tool não escreve em DB direto

**Tools — `evaluate_decision`**

- [ ] Mesma lógica de `evaluate_purchase` mas `decision_request` é o texto bruto recebido + `value` opcional anexado
- [ ] Retorno mesma estrutura

**Tools — `get_recent_decisions`**

- [ ] Lê `debate_session` com `status=completed` ordenado por `updated_at desc`
- [ ] Aplica `limit` e filter `recommendation`
- [ ] Cada item: `{debate_id, completed_at, decision_request, recommendation, confidence}` — extrai do `debate_session.snapshot_data` (campo `decision_request`) e dos campos de veredito (storage exato definido pela feature 65)
- [ ] Lista vazia → `Result.from_ok({"decisions": []})`
- [ ] Sem custo de LLM

**Concorrência**

- [ ] Antes de iniciar debate, verifica `debate_session` com `status=paused_awaiting_user` para o `uid`; se existe, atualiza para `abandoned` E loga warning
- [ ] Após `abandoned`, `conversation_session.state` deve ser resetada se estava `awaiting_debate_answer` (mas isso é responsabilidade do `DebateService`, não desta tool)

**Tests (unit)**

- [ ] `test_evaluate_purchase_input_validates_total_value`
- [ ] `test_evaluate_purchase_input_validates_installments`
- [ ] `test_evaluate_purchase_input_strips_description`
- [ ] `test_evaluate_decision_input_min_length`
- [ ] `test_get_recent_decisions_input_validates_limit`
- [ ] `test_get_recent_decisions_input_validates_recommendation_enum`

**Tests (integration)**

- [ ] `test_evaluate_purchase_happy_path` — `DebateService` mockado retorna veredito completed; assert `Result.from_ok` com keys esperadas
- [ ] `test_evaluate_purchase_pause` — mock retorna `{"status": "paused", "question": "...", "debate_id": "..."}`; assert tool propaga
- [ ] `test_evaluate_purchase_timeout` — mock levanta `DebateTimeoutError`; assert `Result.from_fail(internal, ...)`
- [ ] `test_evaluate_purchase_budget_exceeded_propagates` — mock levanta `BudgetExceededError`; assert exception propaga (não captura aqui)
- [ ] `test_evaluate_purchase_concurrent_pending_marks_abandoned` — pré-popular `debate_session` com `status=paused_awaiting_user` para o uid; chamar `evaluate_purchase` com mock que retorna `completed`; assert que a sessão anterior virou `abandoned`
- [ ] `test_evaluate_decision_uses_raw_request` — assert `DebateService.run_debate` foi chamado com `decision_request` preservando o texto
- [ ] `test_get_recent_decisions_filters_status_completed`
- [ ] `test_get_recent_decisions_filters_recommendation`
- [ ] `test_get_recent_decisions_empty`

**Convenções**

- [ ] Code em inglês
- [ ] `loguru` em logs; sem `print`
- [ ] Tools owns_session
- [ ] Pydantic v2
- [ ] `Decimal` em monetários
- [ ] Sem migration de schema
- [ ] `pytest` (suíte completa) passa
- [ ] `ruff check polaris tests` passa

---

## Fora do Escopo

- **Motor de debate** — bloco 1.7 inteiro (features 53-65). Esta feature 38 é **fronteira final** que consome `DebateService` quando ele estiver pronto. Mocks nos testes até lá.
- **Snapshot builder** — feature [`53_debate_snapshot`](../53_debate_snapshot/spec.md). `evaluate_purchase` chama `DebateService.run_debate(decision_request)` que internamente delega ao snapshot builder.
- **Juiz determinístico** — feature [`63_deterministic_judge`](../63_deterministic_judge/spec.md).
- **Formatter LLM** — feature [`64_debate_formatter`](../64_debate_formatter/spec.md).
- **Pausa/retomada** lógica — features [`61_need_info_aggregation`](../61_need_info_aggregation/spec.md) e [`62_debate_checkpointer`](../62_debate_checkpointer/spec.md). Esta tool 38 só **observa** a pausa via retorno do `DebateService`.
- **Outras tools de análise** (ex.: `simulate_purchase`, `compare_decisions`) — não previstas no MVP.
- **Edição de decisão antiga** — fora; debates são imutáveis.
- **Re-debate** com mesmos inputs — fora; usuário chama `evaluate_purchase` de novo (debate novo, snapshot novo).
- **Persistência paralela em outras tabelas** (ex.: `analysis_history`) — `debate_session` já é o registro canônico.
- **Suporte a múltiplos debates simultâneos** por usuário — schema.md invariante "no máximo 1 paused_awaiting_user". Concorrência aterrissa se aparecer demanda.
- **`evaluate_decision` com follow-up multi-turn (decision tree)** — fora; cada chamada é debate independente.
- **Threshold de "decisão pequena demais"** — orquestrador (feature 33) decide via classificação semântica; não há cap de valor aqui.
