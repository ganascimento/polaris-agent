# Tasks — Feature 38: tools_analysis

## Antes de Começar

Leia antes de escrever qualquer linha:

- `.specs/features/38_tools_analysis/spec.md`
- `CLAUDE.md`:
  - "Em `polaris/tools/`: 1 arquivo por grupo"
  - "Pydantic v2"
- `.specs/prd.md` [§5.5](../../prd.md#55-crítica-de-decisões-financeiras), [§6](../../prd.md#6-arquitetura-dos-agentes), [§6.4](../../prd.md#64-protocolo-de-debate), [§9.4](../../prd.md#94-avaliação-de-compra--debate-multi-agente)
- `.specs/tools.md` [§6.5](../../tools.md#65-grupo-analysis)
- `.specs/schema.md` — `debate_session`, `conversation_session.state=awaiting_debate_answer`
- `.specs/features/33_tool_loader_dispatcher/spec.md` — `Result`, registry, `ToolContext` para passar `telegram_user_id`
- `.specs/features/34_tools_expenses/spec.md` — padrão schemas + tools
- **Specs de bloco 1.7 (features 53-65)** — fronteira do `DebateService` que esta tool consome. Importante para conhecer a interface esperada
- `polaris/tools/analysis.py` (stub)
- `polaris/db/models/debate_session.py`

Não ler:

- Specs de features 36, 37, 39 (irmãs)
- Implementações detalhadas das features 53-65 (foco aqui é o contrato)

---

## Plano de Execução

TDD aplica — schemas + 3 tools + lógica de pausa + concorrência.

**Pré-requisito (atualizado 2026-05-04):** features do bloco 1.7 (53-65) **todas concluídas**. A interface real é `DebateOrchestrator.run_decision_with_timeout(debate_id=...)` (feature 65), não `DebateService.run_debate(...)`.

- **Grupo 1 — testes** (sequencial, **pausa para aprovação**): unit (schemas) + integration (tools com `DebateOrchestrator` mockado).
- **Grupo 2 — schema change + persistência do veredito** (sequencial após aprovação): coluna `verdict_data` em `debate_session` + migration 0008 + nó `format` que persiste.
- **Grupo 3 — schemas + tools** (sequencial após Grupo 2): popular `polaris/tools/analysis.py`, `_schemas/analysis.py`, `repository.list_recent_for_user`, factory helper que monta os agentes reais.

---

### Grupo 1 — Testes (um agente)

**Tarefa:** escrever testes — sem implementar.

1. Estrutura:
   - `tests/unit/tools/test_analysis_schemas.py`
   - `tests/integration/tools/test_tools_analysis.py`

2. Cobertura conforme spec.md "Tests (unit)" e "Tests (integration)". Notas:
   - **Mock `DebateOrchestrator.run_decision_with_timeout`:** patchar diretamente o método via `unittest.mock.patch` na fronteira que a tool chama:
     ```python
     with patch("polaris.tools.analysis.DebateOrchestrator") as MockOrch:
         instance = MockOrch.return_value
         instance.run_decision_with_timeout.return_value = {
             "status": "completed",
             "verdict": {"recommendation": "proceed", "confidence": "medium", ...},
             "formatted_response": "Recomendo prosseguir...",
             # ... demais campos do DebateGraphState
         }
     ```
   - **Status `paused_awaiting_user`:** mock retorna `{"status": "paused_awaiting_user", "pending_question": {"topic": "horizon investment", "requesting_agents": ["conservative", "investments"], "original_phrasings": [...], "round": 1}, "debate_id": "..."}`; assert tool retorna `Result.from_ok` com mesmos campos.
   - **Timeout:** mock raise `TimeBudgetExceededError(elapsed_s=151, deadline_s=150, last_node=None)`; assert `Result.from_fail(external_dependency, ...)`.
   - **Persistência do veredito:** test que após o nó `format` rodar, `repository.load(debate_id).verdict_data` é dict populated.
   - **Filtro por user em `get_recent_decisions`:** popular 2 debates com user_ids diferentes; chamar tool com `context.telegram_user_id=42`; assert apenas o do 42 retorna.

3. **Parar após criar testes.** Aguardar aprovação.

---

### Grupo 2 — Schema change + verdict persistence (um agente, sequencial após aprovação)

**Tarefa:** adicionar coluna `verdict_data` em `debate_session` e wirear o nó `format` do grafo para escrever ali.

1. Modificar `polaris/db/models/debate_session.py`:
   - Adicionar `verdict_data: Mapped[dict | None] = mapped_column(JSON, nullable=True, default=None)`.
2. Modificar `polaris/debate/domain/debate_session.py`:
   - Adicionar `verdict_data: dict[str, Any] | None = None` no dataclass.
3. Modificar `polaris/debate/mapper.py::DebateSessionMapper.to_entity/to_model` — round-trip `verdict_data`.
4. Modificar `polaris/debate/repository.py::create_with_snapshot` — inicializar `verdict_data=None`.
5. Criar `migrations/versions/0008_add_verdict_data_to_debate_session.py`:
   ```python
   def upgrade() -> None:
       with op.batch_alter_table("debate_session") as batch:
           batch.add_column(sa.Column("verdict_data", sa.JSON(), nullable=True))

   def downgrade() -> None:
       with op.batch_alter_table("debate_session") as batch:
           batch.drop_column("verdict_data")
   ```
6. Atualizar `_COLUMNS_ADDED_LATER` em `migrations/versions/0001_initial_schema.py` com `("debate_session", "verdict_data")`.
7. Modificar `polaris/debate/graph/nodes.py::make_format_node`:
   - Receber `session_factory` como parâmetro.
   - Após produzir `formatted_response`, abrir session, ler debate, escrever `debate.verdict_data = state["verdict"]`, salvar.
8. Modificar `polaris/debate/graph/builder.py::build_debate_graph` — passar `session_factory` para `make_format_node`.
9. Adicionar `def list_recent_for_user(self, *, telegram_user_id: int, limit: int = 10, statuses: tuple[DebateStatus, ...] = (DebateStatus.completed, DebateStatus.paused_awaiting_user)) -> list[DebateSession]` em `DebateSessionRepository`. Sort por `updated_at DESC`.
10. Rodar testes do bloco 1.7 + os novos da feature 38 → verde para a parte de schema.

---

### Grupo 3 — Schemas + Tools + Orchestrator factory (um agente, sequencial após Grupo 2)

**Tarefa:** entregar schemas Pydantic, factory helper que monta agentes/judge/formatter, e popular `polaris/tools/analysis.py`.

> **Nota crítica:** os blocos de código abaixo eram esboços baseados na API antiga (`DebateService.run_debate(uid, decision_request, locale)`). A API real (features 53-65) é diferente e o handler deve usar:
>
> 1. `DecisionRequest(...)` (dataclass de `polaris.debate`)
> 2. `SnapshotService(session).materialize(telegram_user_id=..., decision_request=..., today=...)`
> 3. `DebateSessionRepository(session).create_with_snapshot(...)` → `debate_id`
> 4. `commit()` antes de qualquer chamada LLM (auditoria)
> 5. Factory helper monta `DebateOrchestrator` com agentes Conservative/QoL/Investments via `get_llm()`, `DeterministicJudge()`, `DebateFormatter(llm_factory=..., locale=...)`.
> 6. `orch.run_decision_with_timeout(debate_id=...)` → `DebateGraphState`
> 7. Tradução do `DebateGraphState` para `Result.from_ok(...)` conforme spec.md.
>
> Reescrever os blocos de código abaixo seguindo essa interface real antes de implementar.



1. Criar `polaris/tools/_schemas/analysis.py`:
   ```python
   from decimal import Decimal
   from typing import Literal

   from pydantic import BaseModel, ConfigDict, Field, field_validator


   class EvaluatePurchaseInput(BaseModel):
       model_config = ConfigDict(extra="forbid")

       description: str = Field(min_length=3)
       total_value: Decimal = Field(gt=0)
       installments: int = Field(default=1, ge=1, le=120)
       intent: str | None = None

       @field_validator("description")
       @classmethod
       def _strip_description(cls, value: str) -> str:
           value = value.strip()
           if not value:
               raise ValueError("description must not be empty")
           return value


   class EvaluateDecisionInput(BaseModel):
       model_config = ConfigDict(extra="forbid")

       decision_request: str = Field(min_length=10)
       value: Decimal | None = Field(default=None, ge=0)


   class GetRecentDecisionsInput(BaseModel):
       model_config = ConfigDict(extra="forbid")

       limit: int = Field(default=10, ge=1, le=50)
       recommendation: Literal["favorable", "against", "conditional"] | None = None
   ```

2. Modificar `polaris/tools/analysis.py`:
   ```python
   from datetime import UTC, datetime
   from decimal import Decimal

   from langchain_core.tools import StructuredTool
   from loguru import logger
   from sqlalchemy import select

   from polaris.db.engine import get_session
   from polaris.db.enums import DebateStatus
   from polaris.db.models.debate_session import DebateSessionModel
   from polaris.tools._schemas.analysis import (
       EvaluateDecisionInput,
       EvaluatePurchaseInput,
       GetRecentDecisionsInput,
   )
   from polaris.tools.envelope import Result, ResultCode
   from polaris.tools.registry import ToolContext, ToolGroup, register_group


   META_TOOL_DESCRIPTION = (
       "evaluate financial decisions via multi-agent debate; "
       "list past evaluated decisions"
   )


   def _abandon_pending_debates(session, telegram_user_id: int) -> None:
       stmt = select(DebateSessionModel).where(
           DebateSessionModel.telegram_user_id == telegram_user_id,
           DebateSessionModel.status == DebateStatus.paused_awaiting_user,
       )
       pending = session.scalars(stmt).all()
       for ds in pending:
           ds.status = DebateStatus.abandoned
           logger.warning(
               "evaluate: marked previous debate {} as abandoned for uid={}",
               ds.id,
               telegram_user_id,
           )
       session.flush()


   def _build_evaluate_purchase(context: ToolContext):
       def _evaluate_purchase(args: EvaluatePurchaseInput) -> Result:
           # Lazy import to avoid cycle with debate service
           from polaris.debate.service import DebateService, DebateTimeoutError

           parts = [
               f"Buy {args.description} for {args.total_value} BRL",
               f"in {args.installments}x" if args.installments > 1 else "outright",
           ]
           if args.intent:
               parts.append(f"intent: {args.intent}")
           decision_request = "; ".join(parts)
           with get_session() as session:
               try:
                   _abandon_pending_debates(session, context.telegram_user_id)
                   service = DebateService(session)
                   result = service.run_debate(
                       telegram_user_id=context.telegram_user_id,
                       decision_request=decision_request,
                       locale=context.locale,
                   )
                   session.commit()
               except DebateTimeoutError as exc:
                   session.rollback()
                   return Result.from_fail(
                       ResultCode.internal,
                       f"debate timed out: {exc}",
                       retry_hint="try again later",
                   )
               except Exception:
                   session.rollback()
                   raise
           return Result.from_ok(result)

       return _evaluate_purchase


   def _build_evaluate_decision(context: ToolContext):
       def _evaluate_decision(args: EvaluateDecisionInput) -> Result:
           from polaris.debate.service import DebateService, DebateTimeoutError

           decision_request = args.decision_request
           if args.value is not None:
               decision_request = f"{decision_request} (value: {args.value} BRL)"
           with get_session() as session:
               try:
                   _abandon_pending_debates(session, context.telegram_user_id)
                   service = DebateService(session)
                   result = service.run_debate(
                       telegram_user_id=context.telegram_user_id,
                       decision_request=decision_request,
                       locale=context.locale,
                   )
                   session.commit()
               except DebateTimeoutError as exc:
                   session.rollback()
                   return Result.from_fail(
                       ResultCode.internal,
                       f"debate timed out: {exc}",
                       retry_hint="try again later",
                   )
               except Exception:
                   session.rollback()
                   raise
           return Result.from_ok(result)

       return _evaluate_decision


   def _build_get_recent_decisions(context: ToolContext):
       def _get_recent_decisions(args: GetRecentDecisionsInput) -> Result:
           with get_session() as session:
               try:
                   stmt = (
                       select(DebateSessionModel)
                       .where(
                           DebateSessionModel.telegram_user_id == context.telegram_user_id,
                           DebateSessionModel.status == DebateStatus.completed,
                       )
                       .order_by(DebateSessionModel.updated_at.desc())
                       .limit(args.limit)
                   )
                   sessions = session.scalars(stmt).all()
                   decisions = []
                   for ds in sessions:
                       snapshot = ds.snapshot_data or {}
                       decision_request = snapshot.get("decision_request", "")
                       # Verdict location depends on feature 65; assume snapshot stores it
                       verdict = snapshot.get("verdict", {})
                       recommendation = verdict.get("recommendation")
                       confidence = verdict.get("confidence")
                       if args.recommendation and recommendation != args.recommendation:
                           continue
                       decisions.append({
                           "debate_id": ds.id,
                           "completed_at": ds.updated_at.isoformat() if ds.updated_at else None,
                           "decision_request": decision_request,
                           "recommendation": recommendation,
                           "confidence": confidence,
                       })
                   session.commit()
               except Exception:
                   session.rollback()
                   raise
           return Result.from_ok({"decisions": decisions})

       return _get_recent_decisions


   def get_tools(context: ToolContext | None = None) -> list[StructuredTool]:
       if context is None:
           raise RuntimeError("analysis tools require ToolContext")
       return [
           StructuredTool.from_function(
               name="evaluate_purchase",
               description="Trigger multi-agent debate to evaluate a purchase decision.",
               func=_build_evaluate_purchase(context),
               args_schema=EvaluatePurchaseInput,
           ),
           StructuredTool.from_function(
               name="evaluate_decision",
               description="Trigger multi-agent debate for an open-ended financial decision.",
               func=_build_evaluate_decision(context),
               args_schema=EvaluateDecisionInput,
           ),
           StructuredTool.from_function(
               name="get_recent_decisions",
               description="List previously evaluated decisions (status=completed).",
               func=_build_get_recent_decisions(context),
               args_schema=GetRecentDecisionsInput,
           ),
       ]


   register_group(
       ToolGroup(
           name="analysis",
           meta_tool_description=META_TOOL_DESCRIPTION,
           get_tools=get_tools,
       )
   )
   ```
   **Nota arquitetural:** `telegram_user_id` e `locale` chegam via `ToolContext`, criado pelo orquestrador da feature 33 antes de chamar `ToolGroup.get_tools(context)`. Não expor UID no schema do LLM, não usar global/thread-local e não criar bypass específico para `analysis`.

3. Validar:
   - `pytest tests/unit/tools/test_analysis_schemas.py tests/integration/tools/test_tools_analysis.py -v` passa
   - `pytest` (suíte completa) passa
   - `ruff check polaris tests` passa

**Convenções obrigatórias:**

- Code em inglês
- `loguru` em logs; sem `print`
- Tools owns_session
- Pydantic v2
- Decimal em monetários
- Sem migration de schema

---

## Condição de Conclusão

- Todos os critérios de aceitação do `spec.md` satisfeitos
- `pytest tests/unit/tools/test_analysis_schemas.py tests/integration/tools/test_tools_analysis.py` passa
- `pytest` (suíte completa) passa
- `ruff check polaris tests` passa
- Atualizar `.specs/state.md`: `38_tools_analysis` → `concluida`
- Registrar em `.specs/notes.md`:
  - **Feature 38 — `polaris/tools/analysis.py` populado** com 3 tools (`evaluate_purchase`, `evaluate_decision`, `get_recent_decisions`). Custos LLM (~7-10 chamadas/turno em `evaluate_*`) registrados via wrapper das features 12/13.
  - **`telegram_user_id` injetado via `ToolContext`** — `get_tools(context)` cria as tools por request usando `context.telegram_user_id`, `context.locale` e `context.now`. **Onde aplicar:** se outras features precisarem de contexto por request, seguir o contrato do registry em vez de globals/thread-local.
  - **`evaluate_purchase` constrói `decision_request` em inglês** (`"Buy <description> for <total_value> BRL in <installments>x; intent: <intent>"`) — alimenta `DebateService` que opera em inglês internamente.
  - **Concorrência: 1 debate ativo por usuário.** Antes de iniciar, marca debates `paused_awaiting_user` anteriores como `abandoned` (PRD §5.6.5 invariante). Helper `_abandon_pending_debates(session, uid)`.
  - **Status `paused` no retorno** — quando `DebateService.run_debate` pausa por `need_info`, retorno é `{"status": "paused", "question": "...", "debate_id": "..."}`. Orquestrador (feature 33) detecta e devolve a pergunta ao usuário; a próxima resposta entra pelo handler de debate (bloco 1.7), não pelo `run_orchestrator`.
  - **Tools são `write` mas NÃO destrutivas** — sem `confirm`. Trade-off: LLM Turno 1 deve discriminar bem; orquestrador é responsável por evitar debate desnecessário.
  - **`get_recent_decisions` lê de `debate_session`** — `verdict` é assumido em `snapshot_data.verdict` (storage definido pelo bloco 1.7). Caso a feature 65 escolha colunas dedicadas para verdict, ajustar.
