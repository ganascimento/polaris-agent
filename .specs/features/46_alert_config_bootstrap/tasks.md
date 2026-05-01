# Tasks — Feature 46: alert_config_bootstrap

## Antes de Começar

Cada subagent deve ler **apenas**:

- `CLAUDE.md` (raiz do repo) — convenções gerais
- `.specs/features/46_alert_config_bootstrap/spec.md` — escopo, catálogo dos 12 alertas, critérios
- `.specs/notes.md` seções `## Padrões reutilizáveis (consolidados)` e `## Decisões de Implementação (cross-feature)` — `owns_session`, upsert helper, bootstrap de tabelas-config via migration
- `.specs/prd.md` linhas **352–408** (§5.4.2 catálogo + §5.4.3 configuração) via `Read offset=352 limit=57`
- `.specs/schema.md` — apenas a seção `### alert_config` e a seção `### Alertas` em "Invariantes" (use grep + offset)
- `polaris/db/models/alert_config.py` — model existente (não modificar)
- `polaris/db/upsert.py` — assinatura de `upsert` (referência)
- `polaris/cards/` (qualquer arquivo) — slice DDD exemplar para copiar layout (`domain/`, `repository.py`, `service.py`, `mapper.py`)

**Não ler:** `prd.md` em full, `notes.md` em full, qualquer feature folder não-46.

---

## Plano de Execução

3 grupos. Group 1 (testes) é **bloqueante** — pausa pra aprovação. Group 2 e Group 3 rodam **em paralelo** após aprovação.

```
Group 1 (Phase 1): testes      [opus, com pausa]
        ↓ (approval)
Group 2 (domain + repo + service)  [sonnet, paralelo]
Group 3 (migration 0005)            [haiku, paralelo]
        ↓
Final: ruff + pytest
```

---

### Grupo 1 — Phase 1: testes (sequential, mandatory pause)

**Modelo:** herda do orquestrador (Phase 1 codifica contratos).

**Tarefa:** escrever **apenas testes** cobrindo todos os critérios de aceitação do `spec.md`. **Não implementar lógica de produção.** Stubs com `NotImplementedError` são aceitáveis pra que os testes importem.

Passos:

1. Criar `tests/unit/alerts/__init__.py` (vazio).
2. Criar `tests/unit/alerts/test_catalog.py` cobrindo:
   - `test_catalog_has_12_entries`
   - `test_catalog_alert_ids_are_unique`
   - `test_catalog_contains_canonical_ids` — set exato dos 12 IDs do spec.md "Catálogo de Alertas"
   - `test_catalog_thresholds_match_prd` — `low_balance` → `{"min_balance": 0}`, `invoice_above_average` → `{"pct_above_avg_3m": 20}`, `category_over_average` → `{"pct_of_avg_3m": 100}`, `idle_personal_spending` → `{"weeks": 3}`, `subscription_overlimit` → `{"max_per_subcategory": 3}`, `surplus_streak` → `{"months": 3}`, `commitment_ending` → `{"months_ahead": 3}`
   - `test_catalog_alerts_without_parameter_have_none_thresholds` — `bills_due_today`, `invoice_closed`, `new_subscription`, `installment_freed_next`, `overdue_unpaid` têm `default_thresholds is None`
   - `test_get_catalog_entry_known_returns_entry` / `test_get_catalog_entry_unknown_returns_none`
3. Criar `tests/unit/alerts/test_alert_config_entity.py`:
   - `test_alert_config_post_init_accepts_valid_id`
   - `test_alert_config_post_init_rejects_unknown_id` — assert `UnknownAlertError`
4. Criar `tests/integration/alerts/__init__.py`.
5. Criar `tests/integration/alerts/test_alert_config_bootstrap.py` (usa fixture `integration_db`):
   - `test_bootstrap_defaults_inserts_12_rows` — DB vazio → `service.bootstrap_defaults()` → `repo.list_all()` retorna 12 com defaults certos
   - `test_bootstrap_defaults_idempotent` — chamar 2× resulta no mesmo conteúdo
   - `test_bootstrap_defaults_does_not_overwrite_user_changes` — `repo.save(AlertConfig(alert_id="low_balance", enabled=False, ...))`; chama `bootstrap_defaults()`; assert que `low_balance.enabled == False`
   - `test_repository_save_updates_user_changes`
   - `test_repository_get_returns_none_for_missing_id`
   - `test_repository_list_all_returns_ordered_by_alert_id`
   - `test_service_owns_session_when_not_passed` — `AlertConfigService(session=None).bootstrap_defaults()` (use fixture `cli_db` para validar abertura/commit)
6. Criar `tests/integration/alerts/test_alert_config_migration.py`:
   - `test_migration_0005_inserts_12_rows` — após `alembic upgrade head` em DB efêmero, `SELECT count(*) FROM alert_config` == 12 e thresholds batem com catálogo
   - `test_migration_0005_downgrade_removes_12_rows`
   - `test_alembic_drift_after_0005` — `compare_metadata` retorna diff vazio
7. Stubs mínimos pra os testes importarem (em arquivos novos):
   - `polaris/alerts/domain/__init__.py` (vazio)
   - `polaris/alerts/domain/exceptions.py` com `class UnknownAlertError(Exception): ...`
   - `polaris/alerts/domain/catalog.py` com `ALERT_CATALOG = ()` placeholder e `def get_catalog_entry(alert_id): raise NotImplementedError`
   - `polaris/alerts/domain/alert_config.py` com `class AlertConfig: ...` stub levantando `NotImplementedError` no `__post_init__`
   - `polaris/alerts/mapper.py`, `repository.py`, `service.py` com classes/methods stub levantando `NotImplementedError`

Convenções a aplicar:

- Código em inglês; sem docstrings em funções triviais; `respx` strict mode para qualquer LLM (não há LLM aqui — esta feature é DB-only).
- SQLite efêmero via fixture `integration_db`; nunca `:memory:` nem mocks de DB.

**STOP após criar os testes.** Não implementar produção. Apresentar resumo + lista de testes vs critérios e aguardar `approved` / `revise [what]`.

---

### Grupo 2 — Slice DDD `polaris/alerts/` (paralelo com Grupo 3, após aprovação)

**Modelo:** `sonnet` — execução de plano detalhado, sem julgamento de design.

**Tarefa:** implementar catálogo, entidade, mapper, repository e service da slice `alerts/`.

Passos:

1. **`polaris/alerts/domain/catalog.py`** — substituir stub:
   ```python
   from dataclasses import dataclass
   from typing import Any

   @dataclass(frozen=True)
   class AlertCatalogEntry:
       alert_id: str
       default_enabled: bool
       default_thresholds: dict[str, Any] | None
       description: str

   ALERT_CATALOG: tuple[AlertCatalogEntry, ...] = (
       AlertCatalogEntry("low_balance", True, {"min_balance": 0}, "Projected month-end balance below floor"),
       AlertCatalogEntry("overdue_unpaid", True, None, "Bill past due_date and unpaid"),
       AlertCatalogEntry("invoice_above_average", True, {"pct_above_avg_3m": 20}, "Card invoice over 3-month average"),
       AlertCatalogEntry("category_over_average", True, {"pct_of_avg_3m": 100}, "Category spend over 3-month average"),
       AlertCatalogEntry("idle_personal_spending", True, {"weeks": 3}, "No personal/leisure spend for N weeks"),
       AlertCatalogEntry("new_subscription", True, None, "New recurring subscription detected"),
       AlertCatalogEntry("subscription_overlimit", True, {"max_per_subcategory": 3}, "Too many subscriptions in same subcategory"),
       AlertCatalogEntry("installment_freed_next", True, None, "Card installment ending this month frees value next"),
       AlertCatalogEntry("surplus_streak", True, {"months": 3}, "Positive surplus streak — investment opportunity"),
       AlertCatalogEntry("commitment_ending", True, {"months_ahead": 3}, "Long-term commitment ending soon"),
       AlertCatalogEntry("bills_due_today", True, None, "Bills due today reminder"),
       AlertCatalogEntry("invoice_closed", True, None, "Card invoice just closed"),
   )

   def get_catalog_entry(alert_id: str) -> AlertCatalogEntry | None:
       for entry in ALERT_CATALOG:
           if entry.alert_id == alert_id:
               return entry
       return None
   ```

2. **`polaris/alerts/domain/exceptions.py`**:
   ```python
   class UnknownAlertError(Exception):
       def __init__(self, alert_id: str) -> None:
           super().__init__(f"unknown alert_id: {alert_id!r}")
           self.alert_id = alert_id
   ```

3. **`polaris/alerts/domain/alert_config.py`**:
   ```python
   from dataclasses import dataclass
   from datetime import datetime
   from typing import Any

   from polaris.alerts.domain.catalog import ALERT_CATALOG
   from polaris.alerts.domain.exceptions import UnknownAlertError

   _VALID_IDS = frozenset(e.alert_id for e in ALERT_CATALOG)

   @dataclass
   class AlertConfig:
       alert_id: str
       enabled: bool
       thresholds: dict[str, Any] | None
       updated_at: datetime

       def __post_init__(self) -> None:
           if self.alert_id not in _VALID_IDS:
               raise UnknownAlertError(self.alert_id)
   ```

4. **`polaris/alerts/domain/__init__.py`** — re-export: `AlertConfig`, `AlertCatalogEntry`, `ALERT_CATALOG`, `get_catalog_entry`, `UnknownAlertError`.

5. **`polaris/alerts/mapper.py`** — `AlertConfigMapper(Mapper[AlertConfigModel, AlertConfig])`:
   - `to_entity(row)` → `AlertConfig(...)`
   - `to_values(entity)` → `dict` com chaves `alert_id`, `enabled`, `thresholds`, `updated_at` (helper interno para o repo).
   - Seguir padrão de `polaris/cards/mapper.py` (slice exemplar).

6. **`polaris/alerts/repository.py`**:
   ```python
   from datetime import datetime, UTC
   from sqlalchemy import select
   from sqlalchemy.orm import Session

   from polaris.alerts.domain.alert_config import AlertConfig
   from polaris.alerts.mapper import AlertConfigMapper
   from polaris.db.models.alert_config import AlertConfigModel
   from polaris.db.upsert import upsert

   class AlertConfigRepository:
       def __init__(self, session: Session) -> None:
           self._session = session
           self._mapper = AlertConfigMapper()

       def list_all(self) -> list[AlertConfig]:
           rows = self._session.scalars(
               select(AlertConfigModel).order_by(AlertConfigModel.alert_id)
           ).all()
           return [self._mapper.to_entity(r) for r in rows]

       def get(self, alert_id: str) -> AlertConfig | None:
           row = self._session.get(AlertConfigModel, alert_id)
           return self._mapper.to_entity(row) if row else None

       def save(self, config: AlertConfig) -> None:
           upsert(
               self._session, AlertConfigModel,
               conflict_columns=("alert_id",),
               values=self._mapper.to_values(config),
           )

       def bootstrap(self, entries: list[AlertConfig]) -> None:
           if not entries:
               return
           upsert(
               self._session, AlertConfigModel,
               conflict_columns=("alert_id",),
               values=[self._mapper.to_values(e) for e in entries],
               update_columns=[],  # insert-only on conflict; preserve user changes
           )
   ```

7. **`polaris/alerts/service.py`**:
   ```python
   from datetime import datetime, UTC
   from sqlalchemy.orm import Session

   from polaris.alerts.domain.alert_config import AlertConfig
   from polaris.alerts.domain.catalog import ALERT_CATALOG
   from polaris.alerts.repository import AlertConfigRepository
   from polaris.db import engine as _engine_module

   class AlertConfigService:
       def __init__(self, session: Session | None = None) -> None:
           self._session = session

       def bootstrap_defaults(self) -> int:
           entries = [
               AlertConfig(
                   alert_id=e.alert_id,
                   enabled=e.default_enabled,
                   thresholds=e.default_thresholds,
                   updated_at=datetime.now(UTC),
               )
               for e in ALERT_CATALOG
           ]
           if self._session is not None:
               AlertConfigRepository(self._session).bootstrap(entries)
               return len(entries)
           with _engine_module.get_session() as s:
               try:
                   AlertConfigRepository(s).bootstrap(entries)
                   s.commit()
               except Exception:
                   s.rollback()
                   raise
           return len(entries)

       def list_all(self) -> list[AlertConfig]:
           if self._session is not None:
               return AlertConfigRepository(self._session).list_all()
           with _engine_module.get_session() as s:
               return AlertConfigRepository(s).list_all()
   ```

   Padrão `owns_session` — lookup tardio via `_engine_module.get_session()` (notes.md "Padrões reutilizáveis").

8. **`polaris/alerts/__init__.py`** — re-export: `AlertConfig`, `AlertConfigService`, `AlertConfigRepository`, `ALERT_CATALOG`, `AlertCatalogEntry`, `UnknownAlertError`.

9. Após implementação, rodar `pytest tests/unit/alerts tests/integration/alerts -k "not migration"` — todos verdes (tests de migration ficam para validar após Group 3).

---

### Grupo 3 — Migration `0005_alert_config_bootstrap` (paralelo com Grupo 2)

**Modelo:** `haiku` — data migration trivial (12 inserts hardcoded).

**Tarefa:** criar a migration que insere as 12 linhas iniciais em `alert_config`.

Passos:

1. Criar `migrations/versions/0005_alert_config_bootstrap.py`:

   ```python
   """alert_config defaults bootstrap

   Revision ID: 0005
   Revises: 0004
   Create Date: 2026-04-30
   """

   import json
   from datetime import datetime, UTC

   import sqlalchemy as sa
   from alembic import op

   revision: str = "0005"
   down_revision: str | None = "0004"
   branch_labels: str | None = None
   depends_on: str | None = None

   _ALERT_IDS = (
       "low_balance",
       "overdue_unpaid",
       "invoice_above_average",
       "category_over_average",
       "idle_personal_spending",
       "new_subscription",
       "subscription_overlimit",
       "installment_freed_next",
       "surplus_streak",
       "commitment_ending",
       "bills_due_today",
       "invoice_closed",
   )

   _DEFAULTS: list[tuple[str, dict | None]] = [
       ("low_balance", {"min_balance": 0}),
       ("overdue_unpaid", None),
       ("invoice_above_average", {"pct_above_avg_3m": 20}),
       ("category_over_average", {"pct_of_avg_3m": 100}),
       ("idle_personal_spending", {"weeks": 3}),
       ("new_subscription", None),
       ("subscription_overlimit", {"max_per_subcategory": 3}),
       ("installment_freed_next", None),
       ("surplus_streak", {"months": 3}),
       ("commitment_ending", {"months_ahead": 3}),
       ("bills_due_today", None),
       ("invoice_closed", None),
   ]


   def upgrade() -> None:
       table = sa.table(
           "alert_config",
           sa.column("alert_id", sa.String),
           sa.column("enabled", sa.Boolean),
           sa.column("thresholds", sa.JSON),
           sa.column("updated_at", sa.DateTime(timezone=True)),
       )
       now = datetime.now(UTC)
       op.bulk_insert(
           table,
           [
               {
                   "alert_id": alert_id,
                   "enabled": True,
                   "thresholds": thresholds,
                   "updated_at": now,
               }
               for alert_id, thresholds in _DEFAULTS
           ],
       )


   def downgrade() -> None:
       placeholders = ", ".join(f"'{aid}'" for aid in _ALERT_IDS)
       op.execute(f"DELETE FROM alert_config WHERE alert_id IN ({placeholders})")
   ```

2. **Não importar** de `polaris.alerts.domain.catalog` — dados frozen-in-time inline (Alembic data migration pattern).

3. Rodar `pytest tests/integration/alerts/test_alert_config_migration.py` — verde.

---

## Validação Final

1. `ruff format . && ruff check --fix --unsafe-fixes --select F401,I .`
2. `pytest tests/unit/alerts tests/integration/alerts` — todos verdes.
3. `pytest` (suíte completa) — sem regressão.
4. Verificar checkboxes do `spec.md`: 8 critérios de catálogo, 5 de entidade, 6 de repository, 6 de service, 6 de migration, 13 de tests, 6 de convenções.

## Condição de Conclusão

Todos os critérios de aceitação do `spec.md` satisfeitos. Suite completa verde. Atualizar `state.md`: feature `46_alert_config_bootstrap` → `concluida`.
