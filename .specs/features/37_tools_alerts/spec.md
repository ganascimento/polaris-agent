# Feature 37 — tools_alerts

## Objetivo

Entregar o **grupo `alerts`** de tools — gestão da configuração de alertas via chat. Cobre PRD §5.4.3 (Configuração pelo usuário) — usuário diz "desativa o alerta de lazer zerado" / "ajusta o teto de assinaturas pra 50 reais" / "quais alertas tô recebendo?", e o orquestrador atende via tools desta feature.

A feature entrega ~5 tools registradas em `polaris/tools/alerts.py::get_tools()`. Mesmo padrão das features 34/35/36 — schemas Pydantic v2 em `polaris/tools/_schemas/alerts.py`, handlers em `polaris/tools/alerts.py`, owns_session pattern. Não introduz slice nova: `alert_config` já é tabela; lógica simples de CRUD não justifica DDD rico. Cria slice **mínima** `polaris/alerts/` (orchestration/adapter): `service.py` + `repository.py` + `mapper.py` + `domain/alert_config.py` (dataclass leve).

Tools entregues (alinhadas com tools.md §6.4):

| Tool                       | Tipo  | Função                                                                                                                                |
| -------------------------- | ----- | ------------------------------------------------------------------------------------------------------------------------------------- |
| `list_alerts`              | read  | Lista alertas do catálogo com status (`enabled` true/false) e `thresholds` atuais. Inclui descrição estática (do catálogo PRD §5.4.2) |
| `enable_alert`             | write | Marca `enabled=true` para um `alert_id`                                                                                              |
| `disable_alert`            | write | Marca `enabled=false`. **Não destrutiva** (reversível trivial via `enable_alert`); sem confirmação                                    |
| `update_alert_threshold`   | write | Atualiza chave específica em `thresholds` (JSON column). Args: `alert_id`, `key`, `value` (number ou string)                          |
| `list_recent_triggers`     | read  | Lista `alert_history` recentes (`limit` default 10), filtro opcional por `alert_id`. Útil pra "que alertas dispararam essa semana?"  |

**Importante — dependência cruzada:** esta feature depende de [feature 46 (`alert_config_bootstrap`)](../46_alert_config_bootstrap/spec.md), que pré-popula `alert_config` com 1 linha por alerta do catálogo PRD §5.4.2 no first-run. Sem essa pré-população, `list_alerts` retorna lista vazia mesmo se o usuário nunca tocou em nada — UX ruim. **state.md já cita** `37 → 46` como dependência.

Decisões deliberadas:

- **Catálogo dos 12 alertas é code-only** (alinhado com feature 46). Esta feature 37 expõe um helper `polaris/alerts/catalog.py::CATALOG: dict[str, AlertSpec]` com `{alert_id: AlertSpec(description, default_thresholds, ...)}`. `list_alerts` faz `JOIN` lógico do `alert_config` (DB) com `CATALOG` (code). Alert sem entrada no catálogo é warning (loga + omite).
- **Não criar tabela `alert_catalog`** — schema.md "Alertas" deixa claro que catálogo evolui via PR + migration que insere no `alert_config` no bootstrap. Adicionar coluna `description` ou tabela paralela seria duplicação. `CATALOG` em código.
- **`update_alert_threshold` valida via `AlertSpec.thresholds_schema`** (Pydantic). Cada alerta no catálogo declara um schema dos thresholds aceitos (ex.: `MinBalanceThresholds(min_balance: Decimal)`). Tool aceita `key` + `value` opaco; carrega thresholds atuais, faz `{**current, key: value}`, valida via schema, persiste se válido. Schema invalido → `Result.from_fail(invalid_args, "<schema error>", retry_hint=...)`.
- **Resolução de alerta por `alert_id`** — usuário em chat tipicamente diz "o alerta de lazer zerado", não o ID literal. O LLM (Turno 2) **traduz** descrição → ID via `list_alerts` no mesmo turno se precisar. Não fazemos resolução por descrição na tool — o orquestrador é quem entende prosa.
- **`list_alerts` retorna catalog metadata + estado**:
  - `id` (alert_id)
  - `description` (do catálogo, **traduzido via i18n** quando feature 47/48 aterrissar; MVP: string em inglês do catálogo)
  - `enabled` (do `alert_config`)
  - `thresholds` (JSON do `alert_config`)
  - `default_thresholds` (do catálogo — útil pra resetar)
  - `category` (do catálogo — `cashflow | spending | subscription | recurring | summary`)
- **`list_recent_triggers`** — lê de `alert_history` ordenado por `triggered_at` desc; cada item: `{id, alert_id, triggered_at, dedup_key, payload, notified_at}`. Filtro opcional por `alert_id`. Default `limit=10`.
- **i18n parcial**: `description` do catálogo continua em inglês no MVP. Quando feature 48 (alert_formatter_llm) chegar, descrições migram pra `t("alert.<id>.description")`. Esta feature 37 deixa o gancho — `_render_alert(spec, locale)` chama `t()` se a chave existir, senão retorna a string em inglês.
- **Sem destrutiva**: `disable_alert` não exige `confirm`. Razão: trivialmente reversível via `enable_alert`; mensagem do bot é clara ("desativei o alerta X"). Tools.md §5 diz "tools que deletam ou alteram irreversivelmente"; disable é flag.
- **Slice `polaris/alerts/` mínima**:
  ```
  polaris/alerts/
  ├── __init__.py
  ├── catalog.py         # AlertSpec + CATALOG dict
  ├── service.py         # AlertConfigService(session)
  ├── repository.py      # AlertConfigRepository, AlertHistoryRepository
  ├── mapper.py          # AlertConfigMapper, AlertHistoryMapper (mínimos)
  └── domain/
      └── alert_config.py  # dataclass simples
  ```
  Quando feature 47 (`alert_catalog_rules`) chegar, `polaris/alerts/` ganha `domain/services/` com regras determinísticas. Esta feature 37 entrega só o que `tools_alerts` precisa.
- **`AlertHistoryRepository` mínimo** — feature 52 entrega upsert/dedup; aqui só `list_recent(*, alert_id=None, limit)`. Read-only.
- **Catálogo dos 12 alertas (definição em código)**:
  ```
  IDS = ["bills_due_today", "month_close_projection", "overdue_unpaid", "invoice_above_avg",
         "category_over_average", "leisure_idle", "new_subscription", "subscription_overlimit",
         "installment_freed", "consistent_surplus", "long_term_ending", "invoice_closed"]
  ```
  PRD §5.4.2 lista os 12. Esta feature 37 define `AlertSpec` e popula `CATALOG` mas a **lógica de detecção** (regras SQL) fica na feature 47.

Esta feature **não** entrega: catálogo de regras determinísticas (feature 47), formatter LLM (feature 48), jobs do scheduler (features 45, 49), persistência de history pelo job (feature 52). Tem dependência **forte** em feature 46 (bootstrap das linhas).

Destrava: comandos de configuração de alertas via chat. Sem isso, usuário só pode mexer via SQL direto.

---

## Referência nos Specs

- CLAUDE.md: "Em `polaris/tools/`: 1 arquivo por grupo"; "Pydantic v2"; "DDD incremental — slice CRUD simples"
- prd.md: [§5.4.2 Catálogo de alertas](../../prd.md#542-catálogo-de-alertas) (12 alertas listados); [§5.4.3 Configuração pelo usuário](../../prd.md#543-configuração-pelo-usuário); [§9.5 Job das 08h](../../prd.md#95-job-proativo-das-08h--alertas-matinais) (consumidor das mesmas linhas)
- tools.md: [§6.4 Grupo `alerts`](../../tools.md#64-grupo-alerts) — `list_alerts`, `enable_alert`, `disable_alert`, `update_alert_threshold`, `list_recent_triggers`
- schema.md: [`alert_config`](../../schema.md#alert_config), [`alert_history`](../../schema.md#alert_history); invariantes "Alertas" (bootstrap, scheduler, alerta novo)
- use_cases.md: §7 ("Ligar/desligar alerta via chat"; "Ajustar threshold de alerta via chat")

---

## Arquivos Envolvidos

**Criar:**

- `polaris/alerts/__init__.py`:
  - Re-exporta `AlertConfigService`, `AlertSpec`, `CATALOG`, `AlertConfig`
- `polaris/alerts/catalog.py`:
  - `@dataclass(frozen=True) class AlertSpec`: `id: str`, `description: str`, `default_thresholds: dict`, `category: Literal[...]`, `thresholds_schema: type[BaseModel] | None`
  - `CATALOG: dict[str, AlertSpec]` — 12 entradas
  - Cada `AlertSpec` traz seu schema Pydantic de thresholds (ex.: `class MinBalanceThresholds(BaseModel): min_balance: Decimal`)
- `polaris/alerts/domain/__init__.py` (vazio)
- `polaris/alerts/domain/alert_config.py`:
  - `@dataclass class AlertConfig`: `alert_id: str`, `enabled: bool`, `thresholds: dict[str, Any] | None`, `updated_at: datetime | None`
  - `def update_threshold(self, key, value, *, schema_cls)` — domain method que valida via schema e seta
- `polaris/alerts/mapper.py`:
  - `AlertConfigMapper(Mapper[AlertConfigModel, AlertConfig])`
  - `AlertHistoryMapper(Mapper[AlertHistoryModel, AlertHistoryDTO])` — dataclass DTO simples
- `polaris/alerts/repository.py`:
  - `AlertConfigRepository(session)` com `list_all() -> list[AlertConfig]`, `find_by_id(alert_id)`, `save(config)` (upsert por `alert_id` PK)
  - `AlertHistoryRepository(session)` com `list_recent(*, alert_id=None, limit)`
- `polaris/alerts/service.py`:
  - `AlertConfigService(session)`:
    - `list_with_catalog(*, locale=None) -> list[dict]` (faz join entre `alert_config` e `CATALOG`)
    - `enable(alert_id) -> AlertConfig`
    - `disable(alert_id) -> AlertConfig`
    - `update_threshold(alert_id, key, value, *, now) -> AlertConfig` — valida via `CATALOG[alert_id].thresholds_schema`
    - `list_recent_triggers(*, alert_id=None, limit=10) -> list[AlertHistoryDTO]`
- `polaris/tools/_schemas/alerts.py`:
  - `class ListAlertsInput(BaseModel)`: (vazio)
  - `class EnableAlertInput(BaseModel)`: `alert_id: str`
  - `class DisableAlertInput(BaseModel)`: `alert_id: str`
  - `class UpdateAlertThresholdInput(BaseModel)`: `alert_id: str`, `key: str`, `value: float | int | str`
  - `class ListRecentTriggersInput(BaseModel)`: `alert_id: str | None = None`, `limit: int = Field(default=10, ge=1, le=100)`
- `tests/unit/alerts/__init__.py`
- `tests/unit/alerts/test_catalog.py` — `CATALOG` tem 12 entradas, IDs únicos, `default_thresholds` válido contra o `thresholds_schema` correspondente
- `tests/unit/alerts/test_domain.py` — `AlertConfig.update_threshold` valida via schema, rejeita inválido
- `tests/unit/tools/test_alerts_schemas.py`
- `tests/integration/alerts/__init__.py`
- `tests/integration/alerts/test_repository.py` — list_all, find_by_id, save (upsert), list_recent
- `tests/integration/alerts/test_service.py` — list_with_catalog, enable, disable, update_threshold, list_recent_triggers
- `tests/integration/tools/test_tools_alerts.py`

**Modificar:**

- `polaris/tools/alerts.py`:
  - Substituir stub; popular com 5 tools
  - Manter `register_group(...)`

**Não modificar:**

- Schema do banco — `alert_config` e `alert_history` já existem (feature 03)
- `migrations/`

---

## Critérios de Aceitação

**Catálogo `CATALOG`**

- [ ] Tem **exatamente 12** entradas, com IDs alinhados a PRD §5.4.2:
  - `bills_due_today`, `month_close_projection`, `overdue_unpaid`, `invoice_above_avg`, `category_over_average`, `leisure_idle`, `new_subscription`, `subscription_overlimit`, `installment_freed`, `consistent_surplus`, `long_term_ending`, `invoice_closed`
- [ ] IDs únicos (set equality entre keys e a lista esperada)
- [ ] Cada `AlertSpec` tem `description` (não vazia, em inglês), `default_thresholds` (dict possivelmente vazio), `category` (`cashflow | spending | subscription | recurring | summary`), `thresholds_schema` (BaseModel ou None se sem thresholds)
- [ ] `default_thresholds` valida contra `thresholds_schema` quando o schema existe (test loop: `spec.thresholds_schema(**spec.default_thresholds)` não levanta)

**Domain `AlertConfig`**

- [ ] `update_threshold(key, value, schema_cls)` valida via `schema_cls(**{**self.thresholds or {}, key: value})`; se rejeitar, levanta `ValueError`
- [ ] Caso aceito: muta `self.thresholds`

**Repository**

- [ ] `AlertConfigRepository.find_by_id(unknown)` retorna `None`
- [ ] `AlertConfigRepository.list_all()` retorna lista de `AlertConfig` (12 após bootstrap da feature 46)
- [ ] `AlertConfigRepository.save(config)` faz upsert por `alert_id`; preserva `updated_at` monotônico (passar via `values`)
- [ ] `AlertHistoryRepository.list_recent(*, limit=10)` retorna ordenado por `triggered_at desc`; aceita filter `alert_id`

**Service**

- [ ] `list_with_catalog()` faz join entre `alert_config` (DB) e `CATALOG` (code) — entries em DB sem catálogo geram `warning` log mas são omitidas
- [ ] `enable(unknown_id)` → levanta `AlertNotInCatalogError` (`Result.from_fail(not_found, ...)` na tool)
- [ ] `enable(known_id)` → atualiza `alert_config.enabled=True`
- [ ] `disable(known_id)` → idem com `False`
- [ ] `update_threshold(alert_id, key, value)` valida via `CATALOG[alert_id].thresholds_schema`; levanta se inválido; persiste se válido
- [ ] `list_recent_triggers(alert_id=None, limit=10)` lê do `alert_history`

**Tools — `list_alerts`**

- [ ] Sem args → retorna 12 alertas
- [ ] Cada item: `{id, description, enabled, thresholds, default_thresholds, category}`
- [ ] Quando `alert_config` está vazio (feature 46 ainda não rodou — degenerado): retorna `[]` + log warning. **Não levanta**

**Tools — `enable_alert` / `disable_alert`**

- [ ] `alert_id` desconhecido → `Result.from_fail(not_found, "alert id 'xxx' not in catalog", retry_hint="<list of valid ids>")`
- [ ] `alert_id` válido → `Result.from_ok({"alert_id": ..., "enabled": true|false})`
- [ ] Idempotente: enable em alerta já ativo → `Result.from_ok` com no-op (não levanta)

**Tools — `update_alert_threshold`**

- [ ] `alert_id` válido + `key` no schema + `value` válido → atualiza JSON; `Result.from_ok({"alert_id": ..., "thresholds": {...}})`
- [ ] `key` fora do schema → `Result.from_fail(invalid_args, "<schema error>", retry_hint=...)`
- [ ] `value` tipo errado (string onde espera Decimal) → `Result.from_fail(invalid_args, ...)`
- [ ] Alerta sem `thresholds_schema` (`None`) → `Result.from_fail(invalid_args, "alert <id> has no thresholds")`
- [ ] `alert_id` desconhecido → `Result.from_fail(not_found, ...)`

**Tools — `list_recent_triggers`**

- [ ] Sem filtro → últimos 10
- [ ] Com `alert_id` → filtra
- [ ] Cada item: `{id, alert_id, triggered_at, dedup_key, payload, notified_at}`
- [ ] Lista vazia se nada triggered → `Result.from_ok({"triggers": []})`
- [ ] `limit > 100` rejeitado por Pydantic

**Tests (unit)**

- [ ] `test_catalog_has_12_entries`
- [ ] `test_catalog_ids_match_prd`
- [ ] `test_catalog_default_thresholds_validate`
- [ ] `test_catalog_descriptions_non_empty`
- [ ] `test_alert_config_update_threshold_validates`
- [ ] `test_alert_config_update_threshold_rejects_invalid`
- [ ] Schemas — todos os validadores

**Tests (integration)**

- [ ] `test_repository_find_by_id_unknown_returns_none`
- [ ] `test_repository_save_upsert_preserves_updated_at`
- [ ] `test_repository_list_all_returns_existing_entries`
- [ ] `test_history_repo_list_recent_orders_desc`
- [ ] `test_history_repo_list_recent_filters_alert_id`
- [ ] `test_service_list_with_catalog_joins_db_and_code`
- [ ] `test_service_list_with_catalog_skips_unknown_db_id`
- [ ] `test_service_enable_unknown_raises`
- [ ] `test_service_enable_known_persists`
- [ ] `test_service_update_threshold_valid_persists`
- [ ] `test_service_update_threshold_invalid_raises`
- [ ] `test_tools_list_alerts_returns_12`
- [ ] `test_tools_enable_alert_invalid_id`
- [ ] `test_tools_disable_alert_idempotent`
- [ ] `test_tools_update_threshold_persists_only_valid_key`
- [ ] `test_tools_list_recent_triggers_with_filter`

**Convenções**

- [ ] Code em inglês
- [ ] `loguru` em logs; sem `print`
- [ ] Tools owns_session
- [ ] `AlertConfigService` não comita
- [ ] Pydantic v2 em todos os schemas
- [ ] `StructuredTool.from_function` para cada tool
- [ ] Sem migration de schema
- [ ] `pytest` (suíte completa) passa
- [ ] `ruff check polaris tests` passa

---

## Fora do Escopo

- **Catálogo de regras determinísticas** (SQL que avalia o estado e dispara alerta) — feature [`47_alert_catalog_rules`](../47_alert_catalog_rules/spec.md). Esta feature 37 só conhece IDs e thresholds; não roda nenhuma regra.
- **Formatter LLM** (mensagem natural) — feature [`48_alert_formatter_llm`](../48_alert_formatter_llm/spec.md). Aqui as descrições do catálogo são metadata estática.
- **Jobs do scheduler** — features [`45_alerts_scheduler`](../45_alerts_scheduler/spec.md) e [`49_morning_evening_jobs`](../49_morning_evening_jobs/spec.md).
- **Persistência de history pelo job** — feature [`52_alert_history_dedup`](../52_alert_history_dedup/spec.md). Esta feature 37 só **lê** de `alert_history`.
- **Bootstrap pré-popular `alert_config`** — feature [`46_alert_config_bootstrap`](../46_alert_config_bootstrap/spec.md). Esta feature 37 **depende** de 46 ter rodado; se não rodou, `list_alerts` retorna `[]` graciosamente.
- **Reset de thresholds para default** — não existe tool dedicada; usuário pode chamar `update_alert_threshold` com cada chave do `default_thresholds` (LLM resolve via instrução). Feature dedicada se aparecer caso real.
- **Snooze temporário de alerta** — fora; `disable_alert` cobre o pain point.
- **Catálogo dinâmico** (alertas adicionados via chat sem migration) — fora; PRD invariante "alerta novo no catálogo vira migration".
- **i18n completa do catálogo** — feature 48 (formatter) usará `t()`; aqui as `description` ficam em inglês como gancho.
- **Atualização em massa de thresholds** (uma tool com lista) — fora; LLM faz N chamadas se necessário.
- **Histórico de alertas com paginação cursor-based** — `limit` simples atende MVP single-user.

---

## Decisões de Implementação

- **IDs do catálogo seguem feature 46 (já migrada), não os listados acima.** Migration 0005 (feature 46) já populou `alert_config` com os IDs `low_balance`, `overdue_unpaid`, `invoice_above_average`, `category_over_average`, `idle_personal_spending`, `new_subscription`, `subscription_overlimit`, `installment_freed_next`, `surplus_streak`, `commitment_ending`, `bills_due_today`, `invoice_closed`. Renomear esses IDs para os listados originalmente neste spec (ex.: `month_close_projection`, `leisure_idle`, `consistent_surplus`, `long_term_ending`) exigiria nova migration de rename — caro e arriscado para zero ganho. Mantemos os IDs já migrados como canônicos. Acceptance criteria foram interpretados sobre esse conjunto.
- **Catálogo permanece em `polaris/alerts/domain/catalog.py`, não em `polaris/alerts/catalog.py`.** Feature 46 já posicionou ali; mover seria refactor sem ganho. Domain é local apropriado — `AlertCatalogEntry` é value object do domínio.
- **Catálogo estende `AlertCatalogEntry` com dois campos novos** (em vez de criar `AlertSpec` em paralelo): `category: AlertCategory` (Literal) e `thresholds_schema: type[BaseModel] | None`. Mantém um único catálogo, sem duplicação.
- **Schemas Pydantic dos thresholds usam `int` para campos discretos** (`weeks`, `months`, `months_ahead`, `max_per_subcategory`, percentages como `pct_above_avg_3m`/`pct_of_avg_3m`) e `Decimal` apenas para `min_balance`. Razão: `model_dump(mode="json")` serializa Decimal como string, mudando o shape no DB; usar int onde possível mantém o JSON estável após round-trip. Todos os schemas têm `extra="forbid"` para rejeitar chaves desconhecidas.
- **`AlertConfigRepository.list_all_known()` (novo) é a interface usada por `list_with_catalog`** — mapeia cada row e captura `UnknownAlertError`, logando warning e omitindo o row. `list_all()` (existente, strict) permanece para chamadores que esperam invariante de catálogo. Necessário porque `AlertConfig.__post_init__` rejeita IDs órfãos no DB e o spec exige que `list_alerts` skip orphans graciosamente.
- **`AlertConfig.update_threshold` converte `pydantic.ValidationError` em `ValueError`** no boundary do domínio. Pydantic v2 não herda de `ValueError`, mas o resto da slice (e os tools) tratam errors via `except ValueError`. Mensagem original é preservada na causa.
- **Service usa `bool` no `_session is not None` para owns_session** (padrão consistente com features 18-25 e a slice já existente da feature 46). Cada método público tem branch de owns vs. caller-managed.
- **Catálogo em `polaris/alerts/__init__.py` re-exporta `AlertCategory`, `AlertHistoryDTO`, `AlertHistoryRepository`** além dos símbolos da feature 46. Features 47-52 importam via top-level.
