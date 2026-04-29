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

**Pré-requisito:** este feature 38 só pode ser implementado **após** todas as features do bloco 1.7 (53-65) estarem `concluida`. `state.md` cita explicitamente `38 → 65`. Caso esteja desbloqueado, prosseguir; senão, ler a interface esperada do `DebateService` da feature 65 (definida nessa spec) e mockar nos testes integration.

- **Grupo 1 — testes** (sequencial, **pausa para aprovação**): unit (schemas) + integration (tools com `DebateService` mockado).
- **Grupo 2 — schemas + tools** (sequencial após aprovação): popular `polaris/tools/analysis.py`.

Sem grupo 3 — feature pequena.

---

### Grupo 1 — Testes (um agente)

**Tarefa:** escrever testes — sem implementar.

1. Estrutura:
   - `tests/unit/tools/test_analysis_schemas.py`
   - `tests/integration/tools/test_tools_analysis.py`

2. Cobertura conforme spec.md "Tests (unit)" e "Tests (integration)". Notas:
   - **Mock `DebateService`:** patchar `polaris.debate.service.DebateService` (caminho que feature 65 fixar) ou injetar via dependency:
     ```python
     @pytest.fixture
     def mock_debate_service(monkeypatch):
         from polaris.tools import analysis as analysis_module
         mock = MagicMock()
         monkeypatch.setattr(analysis_module, "DebateService", mock)
         return mock
     ```
   - Caso `DebateService` ainda não exista (bloco 1.7 não chegou), criar **stub** em `polaris/debate/service.py` com `class DebateService: def __init__(session): ...` e `def run_debate(...)` que levanta `NotImplementedError`. Patchar para mock nos testes.
   - **Concorrência:** popular fixture `debate_session` com `status=paused_awaiting_user` para `uid=42`; chamar `evaluate_purchase` mockando `DebateService.run_debate` retornando `completed`; assert via SQL que a sessão anterior virou `abandoned`
  - **Context propagation:** construir as tools chamando `get_tools(ToolContext(telegram_user_id=42, locale="pt-BR", now=...))`; assert `DebateService.run_debate` foi chamado com `telegram_user_id=42` e `locale="pt-BR"` (ou similar — confirmar pela API definida pela feature 65)
   - **Status `paused`:** mock retorna `{"status": "paused", "question": "qual sua reserva?", "debate_id": "abc"}`; assert tool retorna `Result.from_ok` com mesmos campos

3. **Parar após criar testes.** Aguardar aprovação.

---

### Grupo 2 — Schemas + Tools (um agente, sequencial após aprovação)

**Tarefa:** entregar schemas Pydantic e popular `polaris/tools/analysis.py`.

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
