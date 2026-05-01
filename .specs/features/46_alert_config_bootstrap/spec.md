# Feature 46 — alert_config_bootstrap

## Objetivo

Pré-popular a tabela [`alert_config`](../../schema.md#alert_config) no first-run com **1 linha por alerta do catálogo** ([PRD §5.4.2](../../prd.md#542-catálogo-de-alertas)) — `enabled = true` e `thresholds = defaults` de [PRD §5.4.3](../../prd.md#543-configuração-pelo-usuário). Sem essa pré-população, o scheduler de alertas (feature 47, `alert_catalog_rules`) não tem onde ler config em runtime — a invariante de [schema.md "Alertas"](../../schema.md#alertas) exige: _"Scheduler nunca usa defaults hardcoded em runtime — sempre lê de `alert_config`. Isso garante que ajustes do usuário valem na próxima execução do job."_ Esta feature destrava todo o Bloco 1.6 (alertas + jobs proativos): 47 (regras determinísticas), 48 (formatter LLM) e 49 (jobs 08h/20h) leem `alert_config` para decidir o que avaliar e com qual limiar; e a feature 37 (`tools_alerts`) expõe via chat as tools `enable_alert`, `disable_alert`, `update_alert_threshold` que escrevem nessa mesma tabela.

A feature entrega:

1. **Catálogo canônico em código.** `polaris/alerts/domain/catalog.py` define os 12 alertas com `alert_id` (string snake_case), `default_enabled` (bool, sempre `True` no MVP), `default_thresholds` (dict ou `None`), e `description` (label interno em inglês para logging/CLI futuro). Fonte única de verdade para o serviço de bootstrap e para qualquer caller que precise enumerar o catálogo (tools_alerts, scheduler).
2. **Slice DDD `polaris/alerts/`.** Layout completo: `domain/alert_config.py` (entidade `AlertConfig`), `domain/catalog.py` (catálogo), `domain/exceptions.py` (`UnknownAlertError`), `repository.py` (`AlertConfigRepository`), `mapper.py` (`AlertConfigMapper`), `service.py` (`AlertConfigService`).
3. **`AlertConfigService.bootstrap_defaults()`.** Método **idempotente** que faz upsert das 12 entradas do catálogo via `polaris.db.upsert.upsert` por `(alert_id,)`. Re-rodar não duplica e **não sobrescreve** ajustes do usuário — `update_columns=[]` (insert-only no conflito). Padrão `owns_session` (notes.md feature 10/18/19/20): se `session=None`, abre `get_session()` próprio e commita.
4. **Migration `0005_alert_config_bootstrap`.** `op.bulk_insert` das 12 linhas com defaults frozen-in-time. Migrations futuras que adicionarem alertas ao catálogo entram como `0006_alert_X` etc. (PRD invariante "Alerta novo no catálogo vira uma migration Alembic que insere a linha correspondente em `alert_config`"). A migration é o canal canônico de pré-população em deploy novo; o `bootstrap_defaults()` do service é a rede de segurança runtime e o caminho usado pelos testes (que rodam SQLite efêmero a partir de `alembic upgrade head`).
5. **Repository com leitura plural.** `list_all() -> list[AlertConfig]`, `get(alert_id) -> AlertConfig | None`, `save(config: AlertConfig)`. Métodos consumidos pela feature 37 (tools_alerts) e pelas features de scheduler (47, 49).

Decisões deliberadas:

- **Catálogo em `polaris/alerts/domain/catalog.py`, não em `polaris/db/enums.py`.** Cada entrada não é só um identificador — carrega defaults estruturados (`thresholds: dict | None`, `default_enabled: bool`). Enum não cabe; uma lista de `frozen dataclass` é o shape natural. Mora em `domain/` porque é parte do **modelo de domínio do alerta**, não infraestrutura.
- **Catálogo é frozen `dataclass(frozen=True)` + `tuple` global.** Imutável. Imports via `from polaris.alerts.domain.catalog import ALERT_CATALOG, AlertCatalogEntry`. Não mutar em runtime.
- **`alert_id` como string canônica em snake_case.** Os 12 IDs ficam congelados desta feature em diante: `bills_due_today`, `low_balance`, `overdue_unpaid`, `invoice_above_average`, `category_over_average`, `idle_personal_spending`, `new_subscription`, `subscription_overlimit`, `installment_freed_next`, `surplus_streak`, `commitment_ending`, `invoice_closed`. PRD §5.6.1 cita `category_over_average`; schema.md cita `low_balance`, `subscription_overlimit`, `idle_personal_spending` — alinhamos.
- **Migration `0005` faz `op.bulk_insert` com `enabled=True`, `thresholds=JSON`, `updated_at=func.current_timestamp()`.** Insert direto, sem `ON CONFLICT` na migration (a tabela é vazia em deploy novo; conflito = bug de dependência mal-resolvida). A **idempotência fica no service** (`bootstrap_defaults` usa upsert) — para testes que rodam `alembic upgrade head` + chamam o service sem expectativa de tabela vazia.
- **`bootstrap_defaults` usa `update_columns=[]`.** Significado: no conflito por `alert_id`, **nada é atualizado**. Razão: o usuário pode ter desligado um alerta ou ajustado threshold; re-rodar bootstrap **não** deve sobrescrever a configuração viva. Bootstrap só **insere o que falta** (alerta novo do catálogo). É a regra do MVP por simplicidade — features futuras que precisem ressetar default têm método dedicado (`reset_to_default(alert_id)`).
- **`thresholds = None` para alertas sem parâmetro.** Coluna é `JSON nullable` no schema; `None` é o estado canônico de "sem ajuste configurável". Alertas com parâmetro guardam dict (ex.: `{"min_balance": 0}`); sem parâmetro guardam `NULL`.
- **`updated_at` em `bootstrap_defaults` passa via `values=` explícito.** Notes.md feature 09: timestamp monotônico em saves rápidos exige passar `datetime.now(UTC)` no upsert em vez de depender do `server_default`/`onupdate`. Para o caso de bootstrap, na prática nunca há save rápido do mesmo alerta, mas mantemos consistência com a convenção do repo.
- **Não chamar `bootstrap_defaults()` no startup.** Migration 0005 já cobre o deploy. Adicionar chamada em `polaris/db/startup.py` adiciona custo (12 upserts no boot) por proteção contra cenário improvável (linha apagada manualmente). O comando CLI `polaris alerts ensure-config` (futuro) ou rerun explícito são caminhos melhores. **Decisão MVP: bootstrap só na migration; service expõe o método para testes e para uso explícito futuro.**
- **`UnknownAlertError`** no domínio quando caller pede `alert_id` que não está no catálogo. Usada por features futuras (37, 47) — esta feature 46 só levanta no `get(unknown_id)` do repository quando tools forem implementadas; aqui é entregue a exceção mas não usada em fluxo principal.
- **Sem alteração de schema.** `alert_config` e `alert_history` já existem desde a migration `0001` (criadas via `Base.metadata.create_all`). Esta feature **só insere dados**.
- **Sem CLI nesta feature.** `polaris alerts list/show/enable/disable/threshold` é parte da feature 37 (`tools_alerts` no chat) e/ou de uma futura `cli_alerts`. Bootstrap roda via migration, sem comando manual no MVP.

Esta feature **não** entrega: regras determinísticas dos alertas (feature 47), formatter LLM (feature 48), scheduler in-process (feature 45), jobs 08h/20h (feature 49), tools de chat para configurar alerta (feature 37), histórico/dedup (feature 52), CLI dedicada para alertas.

Destrava: feature 47 (lê `AlertConfigRepository.list_all()` para iterar regras), feature 49 (mesma leitura no job das 08h/20h), feature 37 (tools `enable_alert`/`disable_alert`/`update_alert_threshold` chamam `AlertConfigService.set_enabled()`/`update_thresholds()` quando elas forem adicionadas).

---

## Referência nos Specs

- CLAUDE.md: "DDD incremental" — slice `alerts/` segue layout completo (catálogo é regra de domínio, threshold é invariante). "Convenções de código" — Pydantic não é domínio; entidade pura como dataclass. "Upsert é regra" — operação criar-ou-atualizar passa por `polaris.db.upsert.upsert`.
- prd.md: [§5.4.1](../../prd.md#541-arquitetura-baseada-em-jobs-agendados) — pipeline determinístico → LLM → agregação; [§5.4.2](../../prd.md#542-catálogo-de-alertas) — 12 alertas listados; [§5.4.3](../../prd.md#543-configuração-pelo-usuário) — defaults e parâmetros configuráveis; [§5.6.1](../../prd.md#561-linguagem-natural--function-calling) — exemplo `update_alert_config(alert='category_over_average', enabled=false)` (canonical IDs).
- schema.md: [`alert_config`](../../schema.md#alert_config) — colunas e tipos; [Invariantes "Alertas"](../../schema.md#alertas) — bootstrap inicial popula uma linha por alerta do catálogo; "Scheduler nunca usa defaults hardcoded em runtime"; "Alerta novo no catálogo vira uma migration Alembic"; nota de upsert por chave única lista `Bootstrap/atualização de alert_config`.
- tools.md: §6.4 grupo `alerts` — `list_alerts`, `enable_alert`, `disable_alert`, `update_alert_threshold` consomem `AlertConfigService` desta feature (implementação dos tools fica na feature 37).
- use_cases.md: §2 (Configuração inicial), §7 (Notificações proativas).

---

## Arquivos Envolvidos

**Criar:**

- `polaris/alerts/domain/__init__.py` — re-exporta `AlertConfig`, `ALERT_CATALOG`, `AlertCatalogEntry`, `UnknownAlertError`
- `polaris/alerts/domain/catalog.py`:
  - `@dataclass(frozen=True) class AlertCatalogEntry` com `alert_id: str`, `default_enabled: bool`, `default_thresholds: dict[str, Any] | None`, `description: str` (label interno em inglês)
  - `ALERT_CATALOG: tuple[AlertCatalogEntry, ...]` com **exatamente 12 entradas** na ordem do PRD §5.4.2 (Conservador → QoL → Investimentos → Transversais)
  - `def get_catalog_entry(alert_id: str) -> AlertCatalogEntry | None` — lookup helper
- `polaris/alerts/domain/alert_config.py`:
  - `@dataclass class AlertConfig` com `alert_id: str`, `enabled: bool`, `thresholds: dict[str, Any] | None`, `updated_at: datetime`
  - `__post_init__` valida `alert_id` contra `{e.alert_id for e in ALERT_CATALOG}`; levanta `UnknownAlertError` em valor desconhecido
- `polaris/alerts/domain/exceptions.py`:
  - `class UnknownAlertError(Exception)` — referência opcional ao catálogo na mensagem
- `polaris/alerts/mapper.py`:
  - `class AlertConfigMapper(Mapper[AlertConfigModel, AlertConfig])` com `to_entity(row)` e `to_values(entity) -> dict` (helper para upsert)
- `polaris/alerts/repository.py`:
  - `class AlertConfigRepository:`
    - `__init__(self, session: Session)`
    - `list_all() -> list[AlertConfig]` — `select(AlertConfigModel).order_by(AlertConfigModel.alert_id)`; mapeia via `AlertConfigMapper`
    - `get(alert_id: str) -> AlertConfig | None` — single fetch por PK
    - `save(config: AlertConfig) -> None` — usa `polaris.db.upsert.upsert` por `(alert_id,)`, passando `updated_at` em `values`
    - `bootstrap(entries: list[AlertConfig]) -> None` — batch upsert por `(alert_id,)` com `update_columns=[]` (insert-only no conflito)
- `polaris/alerts/service.py`:
  - `class AlertConfigService:`
    - `__init__(self, session: Session | None = None)` — pattern `owns_session`
    - `bootstrap_defaults(self) -> int` — itera `ALERT_CATALOG`, monta entidades `AlertConfig`, chama `repo.bootstrap(...)`, retorna número inserido (0 se já existia tudo)
    - `list_all(self) -> list[AlertConfig]` — proxy
    - Padrão `owns_session` quando `session=None`: abre `get_session()`, commita ao final, rollback em erro
- `migrations/versions/0005_alert_config_bootstrap.py`:
  - `revision = "0005"`, `down_revision = "0004"`
  - `upgrade()`: `op.bulk_insert(alert_config_table, [...])` com 12 dicts hardcoded — `alert_id`, `enabled=True`, `thresholds=JSON.dumps(...) ou None`, `updated_at=datetime.now(UTC)` literal
  - `downgrade()`: `op.execute("DELETE FROM alert_config WHERE alert_id IN (...)")` deletando exatamente os 12 IDs (não `DELETE FROM alert_config` cego — preserva eventuais alertas adicionados por migrations futuras se rollback for parcial)
  - **Não** importa de `polaris.alerts.domain.catalog` — dados frozen-in-time inline na migration (regra Alembic clássica para data migrations)
- `tests/unit/alerts/__init__.py`
- `tests/unit/alerts/test_catalog.py` — testa estrutura de `ALERT_CATALOG` (12 entradas, IDs únicos, ordem)
- `tests/unit/alerts/test_alert_config_entity.py` — `AlertConfig.__post_init__` rejeita `alert_id` fora do catálogo
- `tests/integration/alerts/__init__.py`
- `tests/integration/alerts/test_alert_config_bootstrap.py` — service idempotente, upsert, defaults corretos do catálogo
- `tests/integration/alerts/test_alert_config_migration.py` — migration `0005` insere as 12 linhas com defaults certos; rollback remove

**Modificar:**

- `polaris/alerts/__init__.py` (hoje vazio):
  - Re-exportar `AlertConfig`, `AlertConfigService`, `AlertConfigRepository`, `ALERT_CATALOG`, `AlertCatalogEntry`, `UnknownAlertError`
- `polaris/db/models/__init__.py`:
  - Verificar que `AlertConfigModel` já está re-exportado (provavelmente sim; conferir e adicionar se faltar)

**Não modificar:**

- `polaris/db/models/alert_config.py` — model atual já cobre o schema; não tocar
- `migrations/versions/0001_initial_schema.py` — tabela já existe lá; nada a alterar
- `polaris/db/startup.py` — não chamar `bootstrap_defaults()` no startup; migration cobre

---

## Catálogo de Alertas (canonical IDs + defaults)

A ordem abaixo é a ordem do PRD §5.4.2 e deve ser a ordem em `ALERT_CATALOG` e no `op.bulk_insert` da migration:

| #   | `alert_id`               | `default_enabled` | `default_thresholds`             | Origem (PRD §5.4.2)                              |
| --- | ------------------------ | ----------------- | -------------------------------- | ------------------------------------------------ |
| 1   | `low_balance`            | `True`            | `{"min_balance": 0}`             | Projeção de fechamento do mês (Conservador)      |
| 2   | `overdue_unpaid`         | `True`            | `None`                           | Conta vencida e não paga (Conservador)           |
| 3   | `invoice_above_average`  | `True`            | `{"pct_above_avg_3m": 20}`       | Fatura de cartão acima da média (Conservador)    |
| 4   | `category_over_average`  | `True`            | `{"pct_of_avg_3m": 100}`         | Categoria estourando o padrão (Conservador)      |
| 5   | `idle_personal_spending` | `True`            | `{"weeks": 3}`                   | Lazer zerado há N semanas (QoL)                  |
| 6   | `new_subscription`       | `True`            | `None`                           | Assinatura nova detectada (QoL)                  |
| 7   | `subscription_overlimit` | `True`            | `{"max_per_subcategory": 3}`     | Excesso de assinaturas em mesma subcategoria (QoL) |
| 8   | `installment_freed_next` | `True`            | `None`                           | Parcela termina neste mês → libera (Investim.)   |
| 9   | `surplus_streak`         | `True`            | `{"months": 3}`                  | Sobra consistente há N meses (Investim.)         |
| 10  | `commitment_ending`      | `True`            | `{"months_ahead": 3}`            | Compromisso de longo prazo terminando (Investim.) |
| 11  | `bills_due_today`        | `True`            | `None`                           | Contas que vencem hoje (Transversal)             |
| 12  | `invoice_closed`         | `True`            | `None`                           | Fatura fechou (Transversal)                      |

**Total:** 12 alertas. **Ligados por padrão:** 12. **Com parâmetro:** 6 (`low_balance`, `invoice_above_average`, `category_over_average`, `idle_personal_spending`, `subscription_overlimit`, `surplus_streak`, `commitment_ending` → na verdade 7). **Sem parâmetro (`thresholds = None`):** 5 (`overdue_unpaid`, `new_subscription`, `installment_freed_next`, `bills_due_today`, `invoice_closed`).

> Esses IDs ficam **congelados** desta feature em diante. Renomeação no futuro exige migration de rename + atualização de toda string em `alert_history.alert_id` e em código de regras.

---

## Critérios de Aceitação

**Catálogo (`polaris/alerts/domain/catalog.py`)**

- [ ] `ALERT_CATALOG` é uma `tuple` (imutável) com **exatamente 12** instâncias de `AlertCatalogEntry`
- [ ] Todos os 12 `alert_id`s da seção "Catálogo de Alertas" estão presentes; ordem do PRD §5.4.2 preservada
- [ ] `AlertCatalogEntry` é `@dataclass(frozen=True)`; campos: `alert_id: str`, `default_enabled: bool`, `default_thresholds: dict[str, Any] | None`, `description: str`
- [ ] `default_thresholds` é `None` para alertas sem parâmetro (não `{}`); `dict` para alertas com parâmetro
- [ ] `get_catalog_entry("low_balance")` retorna a entrada; `get_catalog_entry("does_not_exist")` retorna `None`
- [ ] Não há `alert_id` duplicado no catálogo (`len({e.alert_id for e in ALERT_CATALOG}) == 12`)

**Entidade `AlertConfig` (`polaris/alerts/domain/alert_config.py`)**

- [ ] `@dataclass`, sem dependência de SQLAlchemy/Pydantic
- [ ] Campos: `alert_id: str`, `enabled: bool`, `thresholds: dict[str, Any] | None`, `updated_at: datetime`
- [ ] `__post_init__` levanta `UnknownAlertError` se `alert_id` não estiver em `ALERT_CATALOG`
- [ ] `AlertConfig(alert_id="low_balance", enabled=True, thresholds={"min_balance": 0}, updated_at=now)` aceita
- [ ] `AlertConfig(alert_id="ghost_alert", ...)` levanta `UnknownAlertError`

**Repository (`polaris/alerts/repository.py`)**

- [ ] `list_all()` retorna `list[AlertConfig]` ordenada por `alert_id`; resultado vazio se tabela vazia
- [ ] `get("low_balance")` retorna `AlertConfig` quando linha existe; `None` quando não existe
- [ ] `save(config)` usa `polaris.db.upsert.upsert` com `conflict_columns=("alert_id",)`; `updated_at` passado em `values` (precisão monotônica — notes.md feature 09)
- [ ] `bootstrap(entries)` chama `upsert` com `update_columns=[]` (insert-only no conflito); re-chamada com mesmas entradas não modifica `updated_at` nem outros campos
- [ ] Repository **nunca** retorna `AlertConfigModel` — sempre `AlertConfig` (entidade) via `AlertConfigMapper`

**Service (`polaris/alerts/service.py`)**

- [ ] `AlertConfigService(session)` aceita sessão externa; service não comita (caller é dono da UoW)
- [ ] `AlertConfigService(session=None)` abre `get_session()` próprio via `_engine_module.get_session()` (lookup tardio — notes.md feature 18); commita no final; rollback em erro
- [ ] `bootstrap_defaults()` itera `ALERT_CATALOG`, constrói `AlertConfig` para cada entrada (`enabled = entry.default_enabled`, `thresholds = entry.default_thresholds`, `updated_at = datetime.now(UTC)`), chama `repo.bootstrap(entries)`, retorna `int` (count de entries que foram inseridas — implementação MVP pode retornar `len(entries)` total ou contar diferença)
- [ ] **Idempotência**: chamar `bootstrap_defaults()` 2x consecutivas resulta no mesmo conteúdo do DB; **não sobrescreve** valores ajustados pelo usuário entre as chamadas
- [ ] `list_all()` proxy para `repo.list_all()`

**Migration (`migrations/versions/0005_alert_config_bootstrap.py`)**

- [ ] `revision = "0005"`, `down_revision = "0004"`
- [ ] `upgrade()` insere **exatamente 12** linhas via `op.bulk_insert` em `alert_config`; cada linha com `alert_id`, `enabled=True`, `thresholds` JSON-encoded (ou `None`), `updated_at` literal
- [ ] `downgrade()` deleta exatamente os 12 IDs (não `DELETE FROM alert_config` cego)
- [ ] Após `alembic upgrade head` em DB vazio, `SELECT count(*) FROM alert_config` = `12`
- [ ] Após `alembic upgrade head` + `alembic downgrade -1`, `SELECT count(*) FROM alert_config` = `0` (apenas as 12 inseridas pela 0005 são removidas)
- [ ] Migration **não importa** de `polaris.alerts.domain.catalog` — dados frozen-in-time inline (Alembic data migration pattern)
- [ ] `compare_metadata` continua zero-diff (migration só insere dados, não altera schema)

**Tests (unit)**

- [ ] `test_catalog_has_12_entries`
- [ ] `test_catalog_alert_ids_are_unique`
- [ ] `test_catalog_contains_canonical_ids` — assert lista exata de IDs (`low_balance`, `overdue_unpaid`, ...)
- [ ] `test_catalog_thresholds_match_prd` — `low_balance` → `{"min_balance": 0}`; `subscription_overlimit` → `{"max_per_subcategory": 3}`; etc.
- [ ] `test_catalog_alerts_without_parameter_have_none_thresholds` — `bills_due_today`, `invoice_closed`, `new_subscription`, `installment_freed_next`, `overdue_unpaid` têm `default_thresholds = None`
- [ ] `test_alert_config_post_init_rejects_unknown_id`
- [ ] `test_alert_config_post_init_accepts_valid_id`
- [ ] `test_get_catalog_entry_known_returns_entry`
- [ ] `test_get_catalog_entry_unknown_returns_none`

**Tests (integration)**

- [ ] `test_bootstrap_defaults_inserts_12_rows` — DB vazio → `service.bootstrap_defaults()` → `repo.list_all()` retorna 12 entradas com defaults
- [ ] `test_bootstrap_defaults_idempotent` — chama 2x; resultado idêntico ao primeiro
- [ ] `test_bootstrap_defaults_does_not_overwrite_user_changes` — usuário desliga `low_balance` (`save(config_with_enabled=False)`); `bootstrap_defaults()` é chamado; assert que `low_balance.enabled` continua `False` (não foi sobrescrito por `update_columns=[]`)
- [ ] `test_repository_save_updates_user_changes` — `save(config)` com `enabled=False` muda a linha; segundo `save` com `enabled=True` reverte
- [ ] `test_repository_get_returns_none_for_missing_id`
- [ ] `test_repository_list_all_returns_ordered_by_alert_id`
- [ ] `test_service_owns_session_when_not_passed` — `AlertConfigService(session=None).bootstrap_defaults()` abre, commita, fecha (usa pattern de `cli_db` para verificar)
- [ ] `test_migration_0005_inserts_12_rows` — após `alembic upgrade head` em DB efêmero, count = 12 e thresholds batem com o catálogo
- [ ] `test_migration_0005_downgrade_removes_12_rows`
- [ ] `test_alembic_drift_after_0005` — `compare_metadata` zero-diff

**Convenções**

- [ ] Código (variáveis, funções, módulos, classes) em inglês; sem strings em pt-BR (catálogo é internal — UX dos alertas é tradução pela camada `i18n/` em features futuras)
- [ ] Sem docstrings em funções triviais; comentário só onde a regra não é óbvia
- [ ] `@dataclass(frozen=True)` em `AlertCatalogEntry` (value object); `@dataclass` em `AlertConfig` (entidade mutável conceitual)
- [ ] Service não acessa `Model` direto; toda leitura/escrita via `AlertConfigRepository`
- [ ] Repository converte `AlertConfigModel` → `AlertConfig` via `AlertConfigMapper` (notes.md feature 03 — `Mapper.to_model` preserva relationships)
- [ ] `loguru` (sem `print` ou `logging` da stdlib); migration sem `logger` (Alembic já tem o seu)
- [ ] `ruff format . && ruff check --fix --unsafe-fixes --select F401,I .` passa
- [ ] `pytest` (suíte completa) passa

---

## Fora do Escopo

- **Regras determinísticas dos alertas (SQL)** — feature [`47_alert_catalog_rules`](../47_alert_catalog_rules/spec.md). Esta feature 46 **só** entrega config; quem avalia "fatura > 20% acima da média" é a 47.
- **Formatter LLM dos alertas** — feature [`48_alert_formatter_llm`](../48_alert_formatter_llm/spec.md).
- **Scheduler in-process** — feature [`45_alerts_scheduler`](../45_alerts_scheduler/spec.md). O scheduler em si (APScheduler, cron registry) precede o uso de `AlertConfigRepository.list_all()` na execução; ambos são pré-requisitos da 47/48/49.
- **Jobs 08h e 20h** — feature [`49_morning_evening_jobs`](../49_morning_evening_jobs/spec.md). É lá que o `bootstrap_defaults` aparece como **comportamento de boot** caso o time decida adicionar a chamada além da migration; MVP confia só na migration.
- **Tools de chat para configurar alerta** (`enable_alert`, `disable_alert`, `update_alert_threshold`) — feature [`37_tools_alerts`](../37_tools_alerts/spec.md). Esta feature 46 entrega o **service** consumido pelas tools; as tools em si ficam na 37.
- **CLI dedicada para alertas** (`polaris alerts list/show/enable/disable/threshold`) — opcional/futuro; MVP não tem (PRD §7.5.6 lista apenas `users`, `llm`, `config`, `locale`, `stats`, `logs`, `db`).
- **Histórico de alertas e dedup** — feature [`52_alert_history_dedup`](../52_alert_history_dedup/spec.md). Outra tabela (`alert_history`), outra invariante.
- **Subcategorias de assinatura** (`streaming`, `gym`, etc.) — já entregues na feature 32 (`subscription_subcategorizer`); aqui só usamos a referência conceitual em `subscription_overlimit`.
- **i18n dos textos de alerta** — feature [`42_i18n_locale`](../42_i18n_locale/spec.md) já entregou a camada; namespace `alert.<id>` aterrissa nos JSONs com a feature 47/48 (esta feature 46 não cria entrada de i18n).
- **Reset de alerta para default em runtime** (sobrescrever ajuste do usuário). Não no MVP. Caller que precise reiniciar config faz `repo.save(AlertConfig(...))` com os defaults manualmente.
