# Tasks — Feature 66: market_rate_table_tools

## Antes de Começar

Ler antes de escrever qualquer código:

- `CLAUDE.md` — convenções gerais. Ler especificamente:
  - "Estrutura de pastas desejada" — `polaris/market/` é uma slice nova; segue layout DDD incremental (CRUD simples).
  - "Layout interno de uma slice (DDD)" — slice CRUD: `domain/<entity>.py` + `repository.py` + `service.py` + `mapper.py`. **Não** criar `domain/services/` (sem regra cross-entidade).
  - "Convenções de código" — Pydantic v2 nas tools; SQLAlchemy 2.x; `Decimal` em monetários; **upsert nativo** obrigatório; logs em inglês.
  - "Camadas — controller / service / domain / repository" — CLI + tools são entrypoints (controllers); `MarketRateService` é application service; entidade é domain pura.
- `.specs/features/66_market_rate_table_tools/spec.md` — contrato e critérios.
- `.specs/prd.md` §6.2.3 (linhas 617–631), §5.6.1 (427–448), §7.5.6 (1109–1186).
- `.specs/schema.md` — `market_rate` tabela; "Chaves únicas" e "Padrão de persistência por chave única" (upsert helper).
- `.specs/tools.md` — §1 (princípios), §3 (grupo `system`), §4 (envelope de erro), §5 (write não-destrutivo não exige confirmação), §6.6 (catálogo `system`).
- `polaris/db/models/market_rate.py` — `MarketRateModel` já existe.
- `polaris/db/upsert.py` — helper `upsert(...)` consolidado pela feature 04. **Reusar.**
- `polaris/db/mapper.py` — `Mapper[ModelT, EntityT]` genérico.
- `polaris/cli/locale.py` — referência do padrão typer subcommand (`show` + `set`).
- `polaris/cli/main.py` — entrypoint Typer; padrão de `app.add_typer(...)`.
- `polaris/tools/system.py` — skeleton existente (registry + `get_tools` vazio).
- `polaris/tools/registry.py`, `polaris/tools/envelope.py` — `Result`, `ResultCode`, `ToolGroup`, `register_group`.
- `polaris/tools/_schemas/alerts.py` — referência de Pydantic schemas para tool args.
- `polaris/tools/alerts.py` — referência de implementação de tool functions com envelope.
- `polaris/alerts/repository.py` + `polaris/alerts/service.py` — referência de slice CRUD com upsert + bootstrap.
- `migrations/versions/0005_alert_config_bootstrap.py` — referência de migration de bootstrap idempotente.
- `tests/integration/conftest.py` — `integration_db_session` fixture.
- `.specs/notes.md` — "Padrões reutilizáveis": `updated_at` passado em `values`; convenção de teste; unique constraints com `Decimal`.

---

## Plano de Execução

4 grupos. **TDD aplica** — repository, service, CLI, tools, e migration são todos testáveis sem LLM.

- **Grupo 1 (sequencial):** testes (repository + service + CLI + tools + migration). **Pausa para aprovação.**
- **Grupo 2 (paralelo, 3 sub-grupos):** (2a) domain + repository + mapper; (2b) service + bootstrap helper; (2c) migration 0006.
- **Grupo 3 (sequencial após 2):** CLI subcommand + integração no `cli/main.py`.
- **Grupo 4 (sequencial após 3):** Tools (`get_market_rates`, `update_market_rate`) registradas no grupo `system`; re-exports; lint.

---

### Grupo 1 — Testes (one agent)

**Tarefa:** Escrever testes antes da implementação.

1. Criar `tests/integration/market/__init__.py`.
2. `tests/integration/market/test_repository.py`:
   - `test_upsert_inserts_when_absent`: DB vazio (sem migration de bootstrap aplicada para esta fixture); `repo.upsert("cdi_yearly", Decimal("11.5"), unit="%/year", now=NOW)` cria a linha; `repo.get("cdi_yearly")` retorna entidade com valores exatos.
   - `test_upsert_updates_when_present`: linha existe; chamar `upsert` com novo `value` atualiza in-place. `updated_at` propaga. `key` permanece.
   - `test_list_all_ordered`: 3 linhas inseridas em ordem aleatória; `list_all()` retorna ordenado por `key` ASC.
   - `test_get_returns_none_when_absent`: key não existe → `None`.
   - `test_repository_returns_entity_not_model`: `assert isinstance(rate, MarketRate)` e que `MarketRateModel` não está no `type(rate).__mro__`.
3. `tests/integration/market/test_service.py`:
   - `test_update_rate_unknown_key_raises`: `service.update_rate("foo", Decimal("5"))` → `UnknownMarketRateError`.
   - `test_update_rate_non_positive_raises`: `service.update_rate("cdi_yearly", Decimal("0"))` → `InvalidMarketRateValueError`. Idem `Decimal("-1")`.
   - `test_update_rate_known_key_updates_value_and_timestamp`: bootstrap defaults; chamar `update_rate("cdi_yearly", Decimal("13.0"))`; `repo.get("cdi_yearly").value == Decimal("13.0")`; `updated_at` posterior ao `created_at` original (estritamente maior — usar `time.sleep(0.001)` se necessário; ver notes.md sobre resolução).
   - `test_update_rate_preserves_unit`: chamar `update_rate("cdi_yearly", Decimal("12"))` em linha com `unit="%/year"` → unit permanece `"%/year"` (não é argumento do tool/service).
   - `test_bootstrap_defaults_idempotent`: chamar 2x `service.bootstrap_defaults(now=NOW1)`, `service.bootstrap_defaults(now=NOW2)`; `list_all()` ainda retorna 4 entries; `value` permanece o default original (NÃO sobrescreve) — cobre a invariância de `on_conflict_do_nothing`.
4. `tests/integration/market/test_bootstrap_migration.py`:
   - `test_migration_populates_defaults`: usar `integration_db_engine` que aplica `alembic upgrade head`; `SELECT key, value, unit FROM market_rate ORDER BY key` retorna exatamente as 4 linhas com valores listados no spec.
   - `test_migration_idempotent_on_reupgrade`: aplicar `upgrade()` 2x manualmente (`alembic upgrade head` é uma opção; se já estiver em head, downgrade para -1, depois upgrade novamente) — afirmar que `list_all` ainda retorna 4 linhas, valores idênticos.
   - `test_migration_does_not_overwrite_user_edits`: aplicar migration; service `update_rate("cdi_yearly", Decimal("13.0"))`; rodar `upgrade()` de novo → cdi_yearly continua `Decimal("13.0")` (não volta pro default).
5. `tests/integration/market/test_cli.py`:
   - Importar `from typer.testing import CliRunner; from polaris.cli.main import app`.
   - `test_show_with_data`: bootstrap aplicado; `runner.invoke(app, ["market", "show"])`; exit_code=0; stdout contém as 4 keys.
   - `test_show_empty_db`: DB sem bootstrap (fixture custom); stdout `"no market rates configured"`; exit_code=0.
   - `test_set_known_key`: `runner.invoke(app, ["market", "set", "cdi_yearly", "13"])`; exit_code=0; stdout contém `"updated cdi_yearly = 13"`. Verifica DB pós-comando.
   - `test_set_unknown_key`: exit_code != 0; stderr/stdout contém `"Unknown key"` e lista as keys conhecidas.
   - `test_set_non_numeric_value`: exit_code != 0; mensagem `"Value must be a number."`.
   - `test_set_negative_value`: exit_code != 0; `"Value must be positive."`.
   - `test_market_no_args_shows_help`: `runner.invoke(app, ["market"])`; exit_code != 0 (typer com `no_args_is_help=True` retorna 2 ou 0 dependendo da versão; verificar empiricamente — afirmar `"Usage:"` em output).
6. `tests/integration/market/test_tools.py`:
   - Importar `from polaris.tools.system import get_tools`; `from polaris.tools.envelope import ResultCode`.
   - `test_get_market_rates_in_system_group`: `tools = get_tools(); names = {t.name for t in tools}; assert "get_market_rates" in names and "update_market_rate" in names`.
   - `test_get_market_rates_returns_4_entries`: bootstrap aplicado; chamar a tool; `result["ok"] is True`; `len(result["data"]["rates"]) == 4`.
   - `test_update_market_rate_unknown_key`: chamar com `key="foo"`; `result["ok"] is False`; `result["error"]["code"] == ResultCode.NOT_FOUND.value`; `retry_hint` lista keys conhecidas.
   - `test_update_market_rate_invalid_value_pydantic`: instanciar `UpdateMarketRateInput(key="cdi_yearly", value=Decimal("0"))` → `pydantic.ValidationError` (gt=0).
   - `test_update_market_rate_success`: bootstrap aplicado; chamar com `key="cdi_yearly"`, `value=Decimal("13")`; `result["ok"] is True`; DB atualizado.
7. Rodar `.venv/bin/pytest tests/integration/market -v`. Esperado: **vermelho** (módulos ainda não existem).

**Convenções obrigatórias:**

- `Decimal` em monetários — nunca `float`.
- `integration_db_session` para tests com DB.
- LLM **não é invocado** em nenhum teste desta feature.
- Código em inglês.

**Pausa para aprovação.** Não implementar produção neste grupo.

---

### Grupo 2a — Domain + repository + mapper (one agent, paralelo)

**Tarefa:** Implementar entidade pura, repository com upsert, mapper.

1. Criar `polaris/market/__init__.py` (re-exports vão ser preenchidos no Grupo 4).
2. Criar `polaris/market/domain/__init__.py` (vazio).
3. Criar `polaris/market/domain/market_rate.py`:
   - `from __future__ import annotations`; imports `dataclasses.dataclass`, `Decimal`, `datetime`.
   - `@dataclass class MarketRate`: campos `key: str`, `value: Decimal`, `unit: str`, `updated_at: datetime`. Não-frozen (precisa mutar via `update`).
   - `def update(self, *, value: Decimal, now: datetime) -> None`:
     - `if value <= 0: raise InvalidMarketRateValueError(f"value must be positive, got {value}")`.
     - `self.value = value; self.updated_at = now`.
4. Criar `polaris/market/domain/exceptions.py`:
   - `class UnknownMarketRateError(Exception): ...`.
   - `class InvalidMarketRateValueError(Exception): ...`.
5. Criar `polaris/market/domain/catalog.py`:
   - `KNOWN_KEYS: frozenset[str] = frozenset({"cdi_yearly", "selic_yearly", "inflation_yearly", "user_benchmark_pct_of_cdi"})`.
   - `_UNIT_FOR: dict[str, str] = {"cdi_yearly": "%/year", "selic_yearly": "%/year", "inflation_yearly": "%/year", "user_benchmark_pct_of_cdi": "pct_of_cdi"}`.
   - `def unit_for(key: str) -> str:` — `try: return _UNIT_FOR[key]; except KeyError as e: raise UnknownMarketRateError(...) from e`.
6. Criar `polaris/market/mapper.py`:
   - `class MarketRateMapper(Mapper[MarketRateModel, MarketRate])` com `to_entity(model) -> MarketRate(key=..., value=..., unit=..., updated_at=...)` e `to_model(entity) -> MarketRateModel(...)` 1:1.
7. Criar `polaris/market/repository.py`:
   - `class MarketRateRepository`:
     - `__init__(self, session: Session): self.session = session; self.mapper = MarketRateMapper()`.
     - `def list_all(self) -> list[MarketRate]:` `stmt = select(MarketRateModel).order_by(MarketRateModel.key)`; `models = self.session.scalars(stmt).all()`; `return [self.mapper.to_entity(m) for m in models]`.
     - `def get(self, key: str) -> MarketRate | None:` `model = self.session.get(MarketRateModel, key); return self.mapper.to_entity(model) if model else None`.
     - `def upsert(self, key: str, value: Decimal, *, unit: str, now: datetime) -> MarketRate:` usar `polaris.db.upsert.upsert_returning(...)` por PK `key` com `values={"key": key, "value": value, "unit": unit, "updated_at": now}` e `update_set={"value": value, "unit": unit, "updated_at": now}`. Retornar `MarketRateMapper().to_entity(returned_model)`.

**Convenções obrigatórias:**

- Repository nunca retorna `Model` cru.
- Upsert via helper — não `SELECT + INSERT/UPDATE`.
- `updated_at` passado em `values` (não `func.current_timestamp()`).
- Sem comentários óbvios.

---

### Grupo 2b — Service (one agent, paralelo)

**Tarefa:** `MarketRateService`.

1. Criar `polaris/market/service.py`:
   - `from datetime import UTC, datetime`; imports.
   - `class MarketRateService`:
     - `__init__(self, session: Session): self.repo = MarketRateRepository(session)`.
     - `def list_all(self) -> list[MarketRate]: return self.repo.list_all()`.
     - `def update_rate(self, key: str, value: Decimal) -> MarketRate:`
       - `if key not in KNOWN_KEYS: raise UnknownMarketRateError(f"unknown key: {key}")`.
       - `if value <= 0: raise InvalidMarketRateValueError("value must be positive")`.
       - `existing = self.repo.get(key); unit = existing.unit if existing else unit_for(key)`.
       - `return self.repo.upsert(key, value, unit=unit, now=datetime.now(UTC))`.
     - `def bootstrap_defaults(self, *, now: datetime) -> None:`
       - Loop sobre `KNOWN_KEYS` ordenado; para cada `key`, `self.repo.upsert(...)` com value default + unit do catálogo. **Pegada idempotente:** o helper `upsert` com `update_set` sempre sobrescreve, então **não usar `upsert` aqui** — em vez disso, usar `polaris.db.upsert.upsert(..., update_set={})` ou `on_conflict_do_nothing`. Convenção: criar método `repo.insert_if_absent(key, value, *, unit, now)` que usa `insert(...).on_conflict_do_nothing(index_elements=["key"])` — adicionar este método ao repository (Grupo 2a já pode incluir; se não, adicionar aqui).
2. **Catálogo de defaults numéricos** vive em `polaris/market/domain/catalog.py` (adicionar):
   - `DEFAULT_VALUES: dict[str, Decimal] = {"cdi_yearly": Decimal("11.50"), "selic_yearly": Decimal("11.75"), "inflation_yearly": Decimal("4.50"), "user_benchmark_pct_of_cdi": Decimal("100.00")}`.
   - Esses mesmos valores são usados na migration 0006 — manter sincronizado entre `catalog.py` e migration. Importar do catalog na migration **não é possível** (migrations devem ser standalone). Repetir os valores; documentar via comentário curto na migration: `# kept in sync with polaris/market/domain/catalog.py::DEFAULT_VALUES`.

**Convenções obrigatórias:**

- Service não chama `session.execute` direto.
- `datetime.now(UTC)` (não `datetime.utcnow()`).

---

### Grupo 2c — Migration 0006 (one agent, paralelo)

**Tarefa:** Migration Alembic com bootstrap idempotente.

1. Criar `migrations/versions/0006_market_rate_bootstrap.py`:
   - `revision = "0006"`, `down_revision = "0005"`, `branch_labels = None`, `depends_on = None`.
   - Imports: `from datetime import UTC, datetime`; `from decimal import Decimal`; `import sqlalchemy as sa`; `from alembic import op`; `from sqlalchemy.dialects.sqlite import insert as sqlite_insert`.
   - `_DEFAULTS: list[tuple[str, Decimal, str]] = [(key, value, unit) for key, value, unit in [("cdi_yearly", Decimal("11.50"), "%/year"), ("inflation_yearly", Decimal("4.50"), "%/year"), ("selic_yearly", Decimal("11.75"), "%/year"), ("user_benchmark_pct_of_cdi", Decimal("100.00"), "pct_of_cdi")]]`. Ordenar por `key` ASC.
   - `def upgrade() -> None:`:
     - `now = datetime.now(UTC)`.
     - `table = sa.table("market_rate", sa.column("key", sa.String), sa.column("value", sa.Numeric(14, 4)), sa.column("unit", sa.String), sa.column("updated_at", sa.DateTime(timezone=True)))`.
     - Loop `for key, value, unit in _DEFAULTS: stmt = sqlite_insert(table).values(key=key, value=value, unit=unit, updated_at=now).on_conflict_do_nothing(index_elements=["key"]); op.execute(stmt)`.
   - `def downgrade() -> None:`:
     - `op.execute(sa.text("DELETE FROM market_rate WHERE key IN (:k1, :k2, :k3, :k4)").bindparams(k1=..., k2=..., k3=..., k4=...))` — best-effort.
2. Validar que a cadeia `0001 → 0002 → ... → 0006` resolve linearmente: `alembic heads` retorna apenas `0006`.

**Convenções obrigatórias:**

- Migration **standalone** — não importa de `polaris/market/`. Valores duplicados (sincronizados via comentário).
- `Decimal` em valores monetários — `sa.Numeric(14, 4)` no `sa.column(...)`.
- Idempotência via `on_conflict_do_nothing`.

---

### Grupo 3 — CLI (one agent, sequencial após 2)

**Tarefa:** `polaris market show` + `polaris market set` + integração em `cli/main.py`.

1. Criar `polaris/cli/market.py`:
   - Imports: `typer`, `Decimal`, `InvalidOperation`, service/repository/exceptions/catalog.
   - `market_app = typer.Typer(no_args_is_help=True, add_completion=False, help="Market rate configuration (used by Investments agent in debate).")`.
   - `@market_app.command("show")` `def market_show() -> None`:
     - `with get_session() as session: rates = MarketRateService(session).list_all()`.
     - Se vazio: `typer.echo("no market rates configured"); return`.
     - Else: para cada rate, `typer.echo(f"{rate.key}: {rate.value} {rate.unit}  (updated {rate.updated_at.isoformat()})")`.
   - `@market_app.command("set")` `def market_set(key: str = typer.Argument(...), value: str = typer.Argument(...)) -> None`:
     - `try: parsed = Decimal(value); except InvalidOperation as e: raise typer.BadParameter("Value must be a number.") from e`.
     - `with get_session() as session:` `try: rate = MarketRateService(session).update_rate(key, parsed); session.commit(); except UnknownMarketRateError as e: session.rollback(); raise typer.BadParameter(f"Unknown key: {key}. Known: {', '.join(sorted(KNOWN_KEYS))}.") from e; except InvalidMarketRateValueError as e: session.rollback(); raise typer.BadParameter("Value must be positive.") from e`.
     - `typer.echo(f"updated {rate.key} = {rate.value} {rate.unit}")`.
2. Modificar `polaris/cli/main.py`:
   - Adicionar `from polaris.cli.market import market_app  # noqa: E402` junto com os outros imports.
   - Adicionar `app.add_typer(market_app, name="market")` na sequência de `add_typer`.

**Convenções obrigatórias:**

- Output em **inglês hardcoded** (CLI admin não passa por i18n).
- Sessão aberta no controller (entrypoint), commit/rollback no controller.
- `typer.BadParameter` para erros de input — exit code != 0 automático.

---

### Grupo 4 — Tools + re-exports + lint (sequencial após 3)

**Tarefa:** Registrar `get_market_rates` e `update_market_rate` no grupo `system`.

1. Criar `polaris/tools/_schemas/market.py`:
   - Imports Pydantic v2.
   - `class GetMarketRatesInput(BaseModel): model_config = ConfigDict(extra="forbid")`.
   - `class UpdateMarketRateInput(BaseModel): key: str = Field(..., min_length=1); value: Decimal = Field(..., gt=0); model_config = ConfigDict(extra="forbid")`. `@field_validator("value", mode="before")` aceita `str` e converte para `Decimal` (LLM tende a passar strings).
2. Modificar `polaris/tools/system.py`:
   - Import `from langchain_core.tools import StructuredTool`; envelope `Result, ResultCode`; `from polaris.market.service import MarketRateService`; `from polaris.market.domain.exceptions import UnknownMarketRateError, InvalidMarketRateValueError`; `from polaris.market.domain.catalog import KNOWN_KEYS`; schemas.
   - `def _get_market_rates(_args: GetMarketRatesInput) -> Result:` — abre sessão, lista, devolve `Result.from_ok({"rates": [{"key": r.key, "value": str(r.value), "unit": r.unit, "updated_at": r.updated_at.isoformat()} for r in rates]})`.
   - `def _update_market_rate(args: UpdateMarketRateInput) -> Result:`:
     - `with get_session() as session:` try `rate = MarketRateService(session).update_rate(args.key, args.value); session.commit()` → `return Result.from_ok({"key": rate.key, "value": str(rate.value), "unit": rate.unit, "updated_at": rate.updated_at.isoformat()})`.
     - `except UnknownMarketRateError:` `session.rollback()` → `Result.from_error(ResultCode.NOT_FOUND, message=f"Unknown market rate key: {args.key}", retry_hint=f"Use one of: {', '.join(sorted(KNOWN_KEYS))}")`.
     - `except InvalidMarketRateValueError:` `session.rollback()` → `Result.from_error(ResultCode.INVALID_ARGS, message="value must be positive")`. *(Pydantic já valida `gt=0`; este branch é defesa contra bugs internos.)*
   - Atualizar `def get_tools(context: ToolContext | None = None) -> list:`:
     ```python
     return [
         StructuredTool.from_function(name="get_market_rates", description="...", args_schema=GetMarketRatesInput, func=_get_market_rates, return_direct=False),
         StructuredTool.from_function(name="update_market_rate", description="...", args_schema=UpdateMarketRateInput, func=_update_market_rate, return_direct=False),
     ]
     ```
3. Atualizar `polaris/market/__init__.py`:
   - `from polaris.market.domain.market_rate import MarketRate`.
   - `from polaris.market.domain.exceptions import UnknownMarketRateError, InvalidMarketRateValueError`.
   - `from polaris.market.domain.catalog import KNOWN_KEYS, unit_for`.
   - `from polaris.market.repository import MarketRateRepository`.
   - `from polaris.market.service import MarketRateService`.
   - `__all__ = [...]`.
4. Rodar `.venv/bin/pytest tests/integration/market -v` → **verde**.
5. Rodar todo o suite: `.venv/bin/pytest -q` para garantir que não há regressão (esperar testes de outras features ainda passarem).
6. Rodar `.venv/bin/ruff check polaris tests migrations` → sem erros.

**Convenções obrigatórias:**

- Pydantic v2 nas tools; `extra="forbid"`.
- Envelope `Result` padronizado; nunca levanta exceção genérica de tool.
- Tool não exige confirmação (write aditivo, conforme tools.md §5).

---

## Condição de Conclusão

- Todos os critérios de aceitação em `spec.md` satisfeitos.
- `.venv/bin/pytest tests/integration/market -v` passa.
- `.venv/bin/pytest -q` (suite completa) passa.
- `.venv/bin/ruff check polaris tests migrations` passa.
- `polaris market show` e `polaris market set <key> <value>` funcionam end-to-end.
- Atualizar `.specs/state.md`: feature 66 → `concluida`.
