# Tasks — Feature 37: tools_alerts

## Antes de Começar

Leia antes de escrever qualquer linha:

- `.specs/features/37_tools_alerts/spec.md`
- `CLAUDE.md`:
  - "Em `polaris/tools/`: 1 arquivo por grupo"
  - "Pydantic v2"; "DDD incremental — slice CRUD simples"
  - "Service não comita"
- `.specs/prd.md` [§5.4.2 Catálogo de alertas](../../prd.md#542-catálogo-de-alertas) — 12 alertas com nomes, descrições e thresholds default; [§5.4.3](../../prd.md#543-configuração-pelo-usuário)
- `.specs/tools.md` [§6.4](../../tools.md#64-grupo-alerts)
- `.specs/schema.md` — `alert_config`, `alert_history`
- `.specs/notes.md` — feature 09 (singleton + `updated_at` em values), feature 22-25 (slices), feature 28 (taxonomia)
- `.specs/features/33_tool_loader_dispatcher/spec.md` — `Result`, registry
- `.specs/features/34_tools_expenses/spec.md` — padrão schemas + tools
- `polaris/db/models/alert_config.py`, `polaris/db/models/alert_history.py`
- `polaris/tools/alerts.py` (stub)

Não ler:

- Specs de features 36, 38, 39 (irmãs)
- Specs detalhadas do bloco 1.6 além da feature 46. Esta feature depende do bootstrap de `alert_config` (46), mas não precisa das regras/jobs/formatter/history das features 45, 47-52.

---

## Plano de Execução

TDD aplica — catálogo extenso, regras de validação cruzada (catalog ↔ config), thresholds Pydantic.

- **Grupo 1 — testes** (sequencial, **pausa para aprovação**): unit (catalog, domain, schemas) + integration (repos, service, tools).
- **Grupo 2 — slice alerts (catalog + domain + mapper + repository + schemas)** (paralelo com 3): código sem service.
- **Grupo 3 — service** (paralelo com 2; final): após domain pronto.
- **Grupo 4 — tools wiring** (sequencial após 2+3).

---

### Grupo 1 — Testes (um agente)

**Tarefa:** escrever testes — sem implementar.

1. Estrutura:
   - `tests/unit/alerts/__init__.py`
   - `tests/unit/alerts/test_catalog.py`
   - `tests/unit/alerts/test_domain.py`
   - `tests/unit/tools/test_alerts_schemas.py`
   - `tests/integration/alerts/__init__.py`
   - `tests/integration/alerts/test_repository.py`
   - `tests/integration/alerts/test_service.py`
   - `tests/integration/tools/test_tools_alerts.py`

2. Cobertura conforme spec.md "Tests (unit)" e "Tests (integration)". Notas:
   - **Catálogo:** asserir set de IDs igual ao esperado da PRD §5.4.2; loop validando `default_thresholds` contra `thresholds_schema` (skipa se schema é `None`)
   - **Thresholds:** popular um alerta no DB com `thresholds={"min_balance": 500}`, chamar `update_threshold("min_balance", 1000)` → ok; chamar `update_threshold("invalid_key", 1)` → erro; chamar `update_threshold("min_balance", "not a number")` → erro
   - **Bootstrap não rodou:** popular DB sem nenhuma linha de `alert_config` (estado pre-feature-46), chamar `list_alerts` → `Result.from_ok({"alerts": []})` + log warning
   - **History:** popular 5 entradas com `triggered_at` distintos; chamar `list_recent(limit=3)` → 3 mais recentes; com filtro de `alert_id` retorna 1

3. **Parar após criar testes.** Aguardar aprovação.

---

### Grupo 2 — Catalog + Domain + Mapper + Repository + Schemas (um agente, paralelo com 3, após aprovação)

**Tarefa:** entregar tudo exceto o service.

1. Criar `polaris/alerts/catalog.py`:
   ```python
   from dataclasses import dataclass
   from decimal import Decimal
   from typing import Literal

   from pydantic import BaseModel, Field


   class _NoThresholds(BaseModel):
       pass


   class MinBalanceThresholds(BaseModel):
       min_balance: Decimal = Field(ge=0)


   class CategoryAvgThresholds(BaseModel):
       overage_pct: Decimal = Field(default=Decimal("0.30"), ge=0, le=1)


   class LeisureIdleThresholds(BaseModel):
       weeks: int = Field(default=2, ge=1, le=12)


   class SubscriptionOverlimitThresholds(BaseModel):
       max_per_subcategory: Decimal = Field(default=Decimal("100"), ge=0)


   # ... (declarar classes para cada threshold do PRD §5.4.2)


   AlertCategory = Literal["cashflow", "spending", "subscription", "recurring", "summary"]


   @dataclass(frozen=True)
   class AlertSpec:
       id: str
       description: str
       category: AlertCategory
       default_thresholds: dict
       thresholds_schema: type[BaseModel] | None


   CATALOG: dict[str, AlertSpec] = {
       "bills_due_today": AlertSpec(
           id="bills_due_today",
           description="Lists fixed bills due today",
           category="cashflow",
           default_thresholds={},
           thresholds_schema=_NoThresholds,
       ),
       "month_close_projection": AlertSpec(
           id="month_close_projection",
           description="Projects end-of-month balance and warns when below threshold",
           category="cashflow",
           default_thresholds={"min_balance": "500"},
           thresholds_schema=MinBalanceThresholds,
       ),
       "overdue_unpaid": AlertSpec(...),
       "invoice_above_avg": AlertSpec(...),
       "category_over_average": AlertSpec(...),
       "leisure_idle": AlertSpec(...),
       "new_subscription": AlertSpec(...),
       "subscription_overlimit": AlertSpec(...),
       "installment_freed": AlertSpec(...),
       "consistent_surplus": AlertSpec(...),
       "long_term_ending": AlertSpec(...),
       "invoice_closed": AlertSpec(...),
   }
   ```
   Preencher cada `AlertSpec` baseado em PRD §5.4.2. Onde PRD não fixar threshold, usar `_NoThresholds` (alerta sem parâmetro).

2. Criar `polaris/alerts/domain/__init__.py` (vazio) e `polaris/alerts/domain/alert_config.py`:
   ```python
   from dataclasses import dataclass
   from datetime import datetime
   from typing import Any

   from pydantic import BaseModel


   class AlertNotInCatalogError(Exception):
       pass


   @dataclass
   class AlertConfig:
       alert_id: str
       enabled: bool
       thresholds: dict[str, Any] | None
       updated_at: datetime | None = None

       def update_threshold(
           self, key: str, value: Any, *, schema_cls: type[BaseModel]
       ) -> None:
           current = self.thresholds or {}
           candidate = {**current, key: value}
           # Pydantic raises on bad input; let it bubble
           validated = schema_cls(**candidate)
           # Re-serialize to dict (preserves Decimal as string consistently)
           self.thresholds = validated.model_dump(mode="json")
   ```

3. Criar `polaris/alerts/mapper.py`:
   - `AlertConfigMapper(Mapper[AlertConfigModel, AlertConfig])`
   - `AlertHistoryMapper(Mapper[AlertHistoryModel, AlertHistoryDTO])` — DTO simples como `@dataclass class AlertHistoryDTO: id, alert_id, triggered_at, dedup_key, payload, notified_at`

4. Criar `polaris/alerts/repository.py`:
   ```python
   from datetime import datetime
   from sqlalchemy import select
   from sqlalchemy.orm import Session

   from polaris.alerts.domain.alert_config import AlertConfig
   from polaris.alerts.mapper import AlertConfigMapper, AlertHistoryDTO, AlertHistoryMapper
   from polaris.db.models.alert_config import AlertConfigModel
   from polaris.db.models.alert_history import AlertHistoryModel
   from polaris.db.upsert import upsert


   class AlertConfigRepository:
       def __init__(self, session: Session) -> None:
           self._session = session
           self._mapper = AlertConfigMapper()

       def list_all(self) -> list[AlertConfig]:
           rows = self._session.scalars(select(AlertConfigModel)).all()
           return [self._mapper.to_entity(r) for r in rows]

       def find_by_id(self, alert_id: str) -> AlertConfig | None:
           row = self._session.get(AlertConfigModel, alert_id)
           return self._mapper.to_entity(row) if row else None

       def save(self, config: AlertConfig) -> AlertConfig:
           values = {
               "alert_id": config.alert_id,
               "enabled": config.enabled,
               "thresholds": config.thresholds,
               "updated_at": config.updated_at,
           }
           upsert(self._session, AlertConfigModel, [values], conflict_keys=["alert_id"])
           self._session.flush()
           refreshed = self._session.get(AlertConfigModel, config.alert_id)
           return self._mapper.to_entity(refreshed)


   class AlertHistoryRepository:
       def __init__(self, session: Session) -> None:
           self._session = session
           self._mapper = AlertHistoryMapper()

       def list_recent(self, *, alert_id: str | None = None, limit: int) -> list[AlertHistoryDTO]:
           stmt = select(AlertHistoryModel).order_by(AlertHistoryModel.triggered_at.desc()).limit(limit)
           if alert_id is not None:
               stmt = stmt.where(AlertHistoryModel.alert_id == alert_id)
           rows = self._session.scalars(stmt).all()
           return [self._mapper.to_entity(r) for r in rows]
   ```

5. Criar `polaris/tools/_schemas/alerts.py` com os 5 schemas listados.

6. Validar `pytest tests/unit/alerts tests/integration/alerts/test_repository.py tests/unit/tools/test_alerts_schemas.py -v` passa.

---

### Grupo 3 — Service (um agente, paralelo com 2, após aprovação)

**Tarefa:** entregar `AlertConfigService`.

1. Criar `polaris/alerts/service.py`:
   ```python
   from datetime import UTC, datetime

   from loguru import logger
   from sqlalchemy.orm import Session

   from polaris.alerts.catalog import CATALOG
   from polaris.alerts.domain.alert_config import AlertConfig, AlertNotInCatalogError
   from polaris.alerts.repository import AlertConfigRepository, AlertHistoryRepository


   class AlertConfigService:
       def __init__(self, session: Session) -> None:
           self._configs = AlertConfigRepository(session)
           self._history = AlertHistoryRepository(session)

       def list_with_catalog(self) -> list[dict]:
           configs = self._configs.list_all()
           result = []
           for c in configs:
               spec = CATALOG.get(c.alert_id)
               if spec is None:
                   logger.warning("alert_config has unknown id: {}", c.alert_id)
                   continue
               result.append({
                   "id": c.alert_id,
                   "description": spec.description,
                   "category": spec.category,
                   "enabled": c.enabled,
                   "thresholds": c.thresholds,
                   "default_thresholds": spec.default_thresholds,
               })
           return result

       def enable(self, alert_id: str, *, now: datetime | None = None) -> AlertConfig:
           return self._set_enabled(alert_id, True, now=now)

       def disable(self, alert_id: str, *, now: datetime | None = None) -> AlertConfig:
           return self._set_enabled(alert_id, False, now=now)

       def _set_enabled(self, alert_id, enabled, *, now) -> AlertConfig:
           if alert_id not in CATALOG:
               raise AlertNotInCatalogError(alert_id)
           effective_now = now or datetime.now(UTC)
           existing = self._configs.find_by_id(alert_id)
           if existing is None:
               existing = AlertConfig(
                   alert_id=alert_id,
                   enabled=enabled,
                   thresholds=CATALOG[alert_id].default_thresholds,
                   updated_at=effective_now,
               )
           else:
               existing.enabled = enabled
               existing.updated_at = effective_now
           return self._configs.save(existing)

       def update_threshold(
           self, alert_id: str, key: str, value, *, now: datetime | None = None
       ) -> AlertConfig:
           if alert_id not in CATALOG:
               raise AlertNotInCatalogError(alert_id)
           spec = CATALOG[alert_id]
           if spec.thresholds_schema is None:
               raise ValueError(f"alert {alert_id!r} has no thresholds")
           effective_now = now or datetime.now(UTC)
           existing = self._configs.find_by_id(alert_id)
           if existing is None:
               existing = AlertConfig(
                   alert_id=alert_id,
                   enabled=True,
                   thresholds=spec.default_thresholds,
                   updated_at=effective_now,
               )
           existing.update_threshold(key, value, schema_cls=spec.thresholds_schema)
           existing.updated_at = effective_now
           return self._configs.save(existing)

       def list_recent_triggers(self, *, alert_id=None, limit=10):
           return self._history.list_recent(alert_id=alert_id, limit=limit)
   ```

2. Modificar `polaris/alerts/__init__.py` com re-exports finais.

3. Validar `pytest tests/integration/alerts/test_service.py -v` passa.

---

### Grupo 4 — Tools wiring (um agente, sequencial após 2+3)

**Tarefa:** popular `polaris/tools/alerts.py` com 5 tools.

1. Modificar `polaris/tools/alerts.py`:
   ```python
   from datetime import UTC, datetime

   from langchain_core.tools import StructuredTool

   from polaris.alerts.domain.alert_config import AlertNotInCatalogError
   from polaris.alerts.service import AlertConfigService
   from polaris.db.engine import get_session
   from polaris.tools._schemas.alerts import (
       DisableAlertInput,
       EnableAlertInput,
       ListAlertsInput,
       ListRecentTriggersInput,
       UpdateAlertThresholdInput,
   )
   from polaris.tools.envelope import Result, ResultCode
   from polaris.tools.registry import ToolContext, ToolGroup, register_group


   META_TOOL_DESCRIPTION = (
       "list/enable/disable alerts, adjust alert thresholds, list recent alert triggers"
   )


   def _list_alerts(_args: ListAlertsInput) -> Result:
       with get_session() as session:
           try:
               result = AlertConfigService(session).list_with_catalog()
               session.commit()
           except Exception:
               session.rollback()
               raise
       return Result.from_ok({"alerts": result})


   def _enable_alert(args: EnableAlertInput) -> Result:
       now = datetime.now(UTC)
       with get_session() as session:
           try:
               config = AlertConfigService(session).enable(args.alert_id, now=now)
               session.commit()
           except AlertNotInCatalogError:
               session.rollback()
               from polaris.alerts.catalog import CATALOG
               return Result.from_fail(
                   ResultCode.not_found,
                   f"alert id {args.alert_id!r} not in catalog",
                   retry_hint=f"valid: {sorted(CATALOG.keys())}",
               )
           except Exception:
               session.rollback()
               raise
       return Result.from_ok({"alert_id": config.alert_id, "enabled": config.enabled})


   def _disable_alert(args: DisableAlertInput) -> Result:
       # ... análogo a _enable_alert


   def _update_alert_threshold(args: UpdateAlertThresholdInput) -> Result:
       now = datetime.now(UTC)
       with get_session() as session:
           try:
               config = AlertConfigService(session).update_threshold(
                   args.alert_id, args.key, args.value, now=now
               )
               session.commit()
           except AlertNotInCatalogError:
               session.rollback()
               return Result.from_fail(ResultCode.not_found, f"alert id {args.alert_id!r}")
           except ValueError as exc:
               session.rollback()
               return Result.from_fail(ResultCode.invalid_args, str(exc))
           except Exception:
               session.rollback()
               raise
       return Result.from_ok(
           {"alert_id": config.alert_id, "thresholds": config.thresholds}
       )


   def _list_recent_triggers(args: ListRecentTriggersInput) -> Result:
       with get_session() as session:
           try:
               triggers = AlertConfigService(session).list_recent_triggers(
                   alert_id=args.alert_id, limit=args.limit
               )
               session.commit()
           except Exception:
               session.rollback()
               raise
       return Result.from_ok(
           {"triggers": [{"id": t.id, "alert_id": t.alert_id, "triggered_at": t.triggered_at.isoformat(),
                          "dedup_key": t.dedup_key, "payload": t.payload,
                          "notified_at": t.notified_at.isoformat() if t.notified_at else None} for t in triggers]}
       )


   def get_tools(context: ToolContext | None = None) -> list[StructuredTool]:
       return [
           StructuredTool.from_function(
               name="list_alerts",
               description="List alerts in the catalogue with current status and thresholds.",
               func=_list_alerts,
               args_schema=ListAlertsInput,
           ),
           StructuredTool.from_function(
               name="enable_alert",
               description="Enable an alert by its catalogue id.",
               func=_enable_alert,
               args_schema=EnableAlertInput,
           ),
           StructuredTool.from_function(
               name="disable_alert",
               description="Disable an alert by its catalogue id (reversible via enable_alert).",
               func=_disable_alert,
               args_schema=DisableAlertInput,
           ),
           StructuredTool.from_function(
               name="update_alert_threshold",
               description="Update a single threshold key for an alert; validates against the catalogue schema.",
               func=_update_alert_threshold,
               args_schema=UpdateAlertThresholdInput,
           ),
           StructuredTool.from_function(
               name="list_recent_triggers",
               description="List the most recently triggered alerts, optionally filtered by alert id.",
               func=_list_recent_triggers,
               args_schema=ListRecentTriggersInput,
           ),
       ]


   register_group(
       ToolGroup(
           name="alerts",
           meta_tool_description=META_TOOL_DESCRIPTION,
           get_tools=get_tools,
       )
   )
   ```

2. Validar:
   - `pytest tests/integration/tools/test_tools_alerts.py -v` passa
   - `pytest` (suíte completa) passa
   - `ruff check polaris tests` passa

**Convenções obrigatórias:**

- Code em inglês
- `loguru` em logs; sem `print`
- Tools owns_session
- `AlertConfigService` não comita
- Pydantic v2 em todos os schemas
- Sem migration de schema

---

## Condição de Conclusão

- Todos os critérios de aceitação do `spec.md` satisfeitos
- `pytest tests/unit/alerts tests/unit/tools/test_alerts_schemas.py tests/integration/alerts tests/integration/tools/test_tools_alerts.py` passa
- `pytest` (suíte completa) passa
- `ruff check polaris tests` passa
- Atualizar `.specs/state.md`: `37_tools_alerts` → `concluida`
- Registrar em `.specs/notes.md`:
  - **Feature 37 — slice `polaris/alerts/` introduzida** (orchestration/adapter mínima): `catalog.py` (12 specs em código), `domain/alert_config.py` (dataclass + `update_threshold`), `repository.py` (`AlertConfigRepository`, `AlertHistoryRepository`), `service.py` (`AlertConfigService`). **Onde aplicar:** features 47 (regras determinísticas) e 48 (formatter) consomem `CATALOG`; feature 52 (history dedup) usa `AlertHistoryRepository`.
  - **Catálogo dos 12 alertas em código** (`polaris/alerts/catalog.py::CATALOG`). PRD §5.4.2 é fonte; alterações exigem PR. Cada `AlertSpec` declara `thresholds_schema` Pydantic; `default_thresholds` validado em test.
  - **`AlertConfigRepository.save` usa upsert por `alert_id` PK** com `updated_at` em values (notes.md feature 09).
  - **`list_alerts` faz join code↔DB** — entries DB sem catálogo são log warning (defensive). Estado pré-feature-46 (DB vazio) retorna `[]` sem levantar.
  - **`disable_alert` não exige confirmação** — disable é flag soft, reversível trivial via `enable_alert`. Não classificado como destrutivo.
  - **`update_alert_threshold` valida via `AlertSpec.thresholds_schema`** (Pydantic). Schema invalido → `Result.from_fail(invalid_args)` com a mensagem do validator no `retry_hint`.
