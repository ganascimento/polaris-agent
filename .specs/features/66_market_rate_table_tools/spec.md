# Feature 66 — market_rate_table_tools

## Objetivo

Entregar a slice **`market`** completa: domínio + repository + service + mapper para a tabela `market_rate` ([schema.md `market_rate`](../../schema.md#market_rate)), bootstrap das taxas iniciais via migration Alembic ([PRD §6.2.3](../../prd.md#623-investimentos--mercado)), comando CLI `polaris market show/set` e tools de chat `get_market_rates` / `update_market_rate` (registradas no grupo `system` — feature 39 amarra outras system tools, mas as duas market são desta feature).

A tabela já existe (modelo `MarketRateModel` em `polaris/db/models/market_rate.py` da feature 03). Esta feature traz tudo o que falta para ela ser **utilizável** pelo agente Investimentos (feature 57), pelo snapshot (feature 53 lê via `MarketRateRepository`) e pelo usuário (CLI + chat).

Destrava: feature 57 (agente Investimentos depende de `market_assumptions` populado), feature 38 (`tools_analysis` usa snapshot que lê market), feature 39 (consolida demais system tools — get_market_rates / update_market_rate já estarão no `polaris/tools/system.py`).

---

## Referência nos Specs

- prd.md: §6.2.3 (Investimentos / Mercado — fonte de dados MVP é `market_rate` estática, defaults pré-populados, atualizáveis via CLI ou chat, linhas 617–631), §5.6.1 (function calling — toda alteração via tool segue envelope de erro padronizado), §7.5.6 (CLI de administração — convenção de subcomandos)
- schema.md: `market_rate` (PK `key`, `value` decimal, `unit` string, `updated_at` timestamp); padrão de upsert por chave única (`insert().on_conflict_do_update()`); convenção `updated_at` passado em `values` (notes.md)
- tools.md: §6.6 grupo `system` — `get_market_rates` (read), `update_market_rate` (write). Envelope de erro padronizado (§4); confirmação não exigida (write aditivo, não destrutivo, §5)
- use_cases.md: §2 (bootstrap pré-popula `market_rate` com defaults), §6 (snapshot inclui `market_assumptions`), §9 (`"CDI agora é 13"` no chat → tool `update_market_rate`)

---

## Arquivos Envolvidos

**Criar:**

- `migrations/versions/0006_market_rate_bootstrap.py` — migration Alembic com `upgrade()` que insere defaults via `insert().on_conflict_do_nothing()` (idempotente — re-rodar não duplica nem sobrescreve valor já editado pelo usuário). Defaults:
  - `("cdi_yearly", Decimal("11.50"), "%/year")` — CDI anual em pct.
  - `("selic_yearly", Decimal("11.75"), "%/year")` — Selic anual.
  - `("inflation_yearly", Decimal("4.50"), "%/year")` — IPCA esperado anual.
  - `("user_benchmark_pct_of_cdi", Decimal("100.00"), "pct_of_cdi")` — benchmark do usuário (ex.: CDB 100% do CDI).
  - `downgrade()` faz `DELETE FROM market_rate WHERE key IN (<as 4 keys>)` apenas se `value` não foi alterado (best-effort: comparar com defaults; se diferiu, manter — usuário já editou).
- `polaris/market/__init__.py` — re-exporta `MarketRate`, `MarketRateService`, `MarketRateRepository`, `UnknownMarketRateError`.
- `polaris/market/domain/__init__.py` — vazio.
- `polaris/market/domain/market_rate.py` — entidade pura:
  - `@dataclass class MarketRate`: `key: str`, `value: Decimal`, `unit: str`, `updated_at: datetime`.
  - Método `update(self, *, value: Decimal, now: datetime) -> None`: muta `value` e `updated_at`; valida `value > 0` (taxas em pct positivas; 0 é considerado configuração não-significativa). Levanta `InvalidMarketRateValueError` se `value <= 0`. Mantém `key` e `unit` imutáveis (taxa "tipo" não muda; só o valor).
- `polaris/market/domain/exceptions.py`:
  - `class UnknownMarketRateError(Exception)` — `key` informado não está em `KNOWN_KEYS`.
  - `class InvalidMarketRateValueError(Exception)` — value <= 0.
- `polaris/market/domain/catalog.py` — `KNOWN_KEYS: frozenset[str] = frozenset({"cdi_yearly", "selic_yearly", "inflation_yearly", "user_benchmark_pct_of_cdi"})`. Service valida contra este set; tentativas de `update_market_rate("foo", 5)` levantam `UnknownMarketRateError`. **Adicionar nova chave** = adicionar aqui + uma migration alembic com o default.
- `polaris/market/repository.py`:
  - `class MarketRateRepository`:
    - `__init__(self, session: Session)`.
    - `list_all(self) -> list[MarketRate]` — todas as linhas, ordenadas por `key` ASC.
    - `get(self, key: str) -> MarketRate | None`.
    - `upsert(self, key: str, value: Decimal, *, unit: str, now: datetime) -> MarketRate` — usa helper `polaris.db.upsert.upsert(...)` em `market_rate` por PK `key`. Passa `updated_at=now` em `values` (não usar `func.current_timestamp()` — ver notes.md).
- `polaris/market/mapper.py` — `class MarketRateMapper(Mapper[MarketRateModel, MarketRate])` com `to_entity` / `to_model` triviais (1:1). `Model` não vaza para service.
- `polaris/market/service.py`:
  - `class MarketRateService`:
    - `__init__(self, session: Session)` — instancia `MarketRateRepository`.
    - `list_all(self) -> list[MarketRate]` — delega ao repository.
    - `update_rate(self, key: str, value: Decimal) -> MarketRate`:
      1. Valida `key in KNOWN_KEYS`; se não, levanta `UnknownMarketRateError`.
      2. Valida `value > 0`; se não, levanta `InvalidMarketRateValueError`.
      3. Determina `unit` lendo `repo.get(key).unit` (linha existe pós-bootstrap); se ausente, infere do catálogo (`unit_for(key)` helper em `catalog.py`: `cdi_yearly`/`selic_yearly`/`inflation_yearly` → `"%/year"`, `user_benchmark_pct_of_cdi` → `"pct_of_cdi"`).
      4. Chama `repo.upsert(key, value, unit=unit, now=datetime.now(UTC))`.
      5. Retorna entidade atualizada.
    - `bootstrap_defaults(self, *, now: datetime) -> None` — opcional, idempotente; útil para testes que partem de DB vazio sem rodar migration. Insere as 4 defaults via repository com `on_conflict_do_nothing`. **A migration 0006 é o caminho de produção**; este método é conveniência de teste.
- `polaris/cli/market.py` — typer subcommand:
  - `market_app = typer.Typer(no_args_is_help=True, add_completion=False, help="Market rate configuration (used by Investments agent in debate).")`.
  - `@market_app.command("show")` `def market_show()`: lista todas as taxas no formato `f"{key}: {value} {unit}  (updated {iso_timestamp})"` ordenado por `key`. Output em inglês hardcoded (convenção CLI).
  - `@market_app.command("set")` `def market_set(key: str = typer.Argument(...), value: str = typer.Argument(...))`: parseia `value` para `Decimal`; chama `MarketRateService.update_rate(key, Decimal(value))`; em sucesso, ecoa `f"updated {key} = {value} {unit}"`. Em `UnknownMarketRateError`: `typer.BadParameter(f"Unknown key: {key}. Known: {', '.join(sorted(KNOWN_KEYS))}.")`. Em `InvalidMarketRateValueError`: `typer.BadParameter("Value must be positive.")`. Em `decimal.InvalidOperation` no parse: `typer.BadParameter("Value must be a number.")`.
- `polaris/tools/_schemas/market.py` — Pydantic schemas dos tool args:
  - `class GetMarketRatesInput(BaseModel)`: sem campos (`model_config = ConfigDict(extra="forbid")`).
  - `class UpdateMarketRateInput(BaseModel)`: `key: str`, `value: Decimal = Field(..., gt=0)`. `model_config = ConfigDict(extra="forbid")`. `@field_validator("value", mode="before")` aceita string e converte para Decimal (LLM tende a passar como string).
- `polaris/tools/system.py` — modificar `get_tools(context)` para incluir as duas market tools:
  - `_get_market_rates(_args: GetMarketRatesInput) -> Result`: abre sessão, chama `MarketRateService.list_all()`, devolve lista serializável `[{"key", "value": str(decimal), "unit", "updated_at": iso}, ...]` em `Result.from_ok({"rates": [...]})`. Sem confirmação.
  - `_update_market_rate(args: UpdateMarketRateInput) -> Result`:
    - Try: `MarketRateService.update_rate(args.key, args.value)` em sessão própria, commit.
    - `UnknownMarketRateError` → `Result.from_error(ResultCode.NOT_FOUND, message=f"Unknown market rate key: {args.key}", retry_hint=f"Use one of: {', '.join(sorted(KNOWN_KEYS))}")`.
    - `InvalidMarketRateValueError` → `Result.from_error(ResultCode.INVALID_ARGS, message="value must be positive")`.
    - Sucesso → `Result.from_ok({"key": rate.key, "value": str(rate.value), "unit": rate.unit, "updated_at": rate.updated_at.isoformat()})`.
  - Adicionar essas duas tools à lista retornada por `get_tools(...)` via `StructuredTool.from_function(...)`.
- `tests/integration/market/__init__.py` — vazio.
- `tests/integration/market/test_repository.py` — repository upsert + list_all + get.
- `tests/integration/market/test_service.py` — service: validações, idempotência do bootstrap, update propaga timestamp.
- `tests/integration/market/test_bootstrap_migration.py` — afirma que após migration 0006 `market_rate` tem as 4 keys com valores esperados; re-rodando upgrade não duplica (idempotência via `on_conflict_do_nothing`).
- `tests/integration/market/test_cli.py` — usa `typer.testing.CliRunner` para `polaris market show` e `polaris market set <key> <value>`; cobre erros (key inválida, value não-numérico, value negativo).
- `tests/integration/market/test_tools.py` — cobre `_get_market_rates` e `_update_market_rate` envelope de saída + erros.

**Modificar:**

- `polaris/cli/main.py` — adicionar `from polaris.cli.market import market_app` e `app.add_typer(market_app, name="market")`.
- `polaris/tools/system.py` — `get_tools(...)` retorna lista contendo as 2 market tools (e mantém a lista vazia/outras existentes para futura feature 39 amarrar locale/llm/system_status).

---

## Critérios de Aceitação

**Migration de bootstrap:**

- [ ] `0006_market_rate_bootstrap.py` segue padrão dos `migrations/versions/000X_*.py` existentes (revision/down_revision/branch_labels/depends_on; `upgrade()` e `downgrade()`).
- [ ] `revision = "0006"`, `down_revision = "0005"` (cadeia: 0001 → 0002 → 0003 → 0004 → 0005 → 0006).
- [ ] `upgrade()` insere as 4 defaults via `sa.dialects.sqlite.insert(...).on_conflict_do_nothing(index_elements=["key"])`. **Não usa** `INSERT OR IGNORE` ad-hoc; usa o padrão Alembic + dialect.
- [ ] Re-rodar `alembic upgrade head` em DB que já tem `market_rate` populado **não duplica nem sobrescreve** linhas existentes.
- [ ] Após `alembic upgrade head` em DB vazio, `SELECT key, value, unit FROM market_rate ORDER BY key` retorna exatamente:
  - `("cdi_yearly", 11.50, "%/year")`
  - `("inflation_yearly", 4.50, "%/year")`
  - `("selic_yearly", 11.75, "%/year")`
  - `("user_benchmark_pct_of_cdi", 100.00, "pct_of_cdi")`
- [ ] `downgrade()` remove as 4 keys (best-effort) — `DELETE FROM market_rate WHERE key IN (...)`.

**Domínio + catálogo:**

- [ ] `MarketRate.update(value=Decimal("0"))` levanta `InvalidMarketRateValueError`.
- [ ] `MarketRate.update(value=Decimal("12.5"), now=...)` muta `self.value` e `self.updated_at`; `key` e `unit` permanecem.
- [ ] `KNOWN_KEYS` é `frozenset` imutável com exatamente 4 elementos.
- [ ] `unit_for(key)` retorna a unit certa para cada key conhecida; key desconhecida → `UnknownMarketRateError`.

**Repository:**

- [ ] `MarketRateRepository.upsert(...)` usa o helper `polaris.db.upsert.upsert(...)` (padrão SQLAlchemy `insert().on_conflict_do_update()`); **não** faz `SELECT + INSERT/UPDATE`.
- [ ] `upsert` passa `updated_at` em `values` explicitamente (notes.md: `func.current_timestamp()` quebra monotonicidade em saves rápidos).
- [ ] `list_all()` retorna `list[MarketRate]` ordenado por `key` ASC.
- [ ] `get(key)` retorna `None` quando key não existe; nunca levanta.
- [ ] Repository **não retorna `MarketRateModel`** — sempre converte via mapper.

**Service:**

- [ ] `MarketRateService.update_rate("foo", Decimal("5"))` → `UnknownMarketRateError`.
- [ ] `MarketRateService.update_rate("cdi_yearly", Decimal("0"))` → `InvalidMarketRateValueError`.
- [ ] `MarketRateService.update_rate("cdi_yearly", Decimal("12.5"))` em DB pós-bootstrap altera `value` e `updated_at`; `unit` preservado em `"%/year"`.
- [ ] `bootstrap_defaults(now=...)` é idempotente — rodar duas vezes não muda valores existentes nem duplica linhas.
- [ ] Service não chama `session.execute / query / add / commit / rollback` direto — só repositories.

**CLI `polaris market`:**

- [ ] `polaris market show` em DB pós-bootstrap imprime 4 linhas, uma por taxa, ordenadas por `key`. Formato: `f"{key}: {value} {unit}  (updated {iso})"`.
- [ ] `polaris market show` em DB sem bootstrap imprime `"no market rates configured"` (linha única) e exit code 0.
- [ ] `polaris market set cdi_yearly 13` atualiza CDI; ecoa `"updated cdi_yearly = 13 %/year"`. Exit code 0.
- [ ] `polaris market set unknown_key 1` exit code != 0 com mensagem mencionando keys conhecidas.
- [ ] `polaris market set cdi_yearly abc` exit code != 0 com `"Value must be a number."`.
- [ ] `polaris market set cdi_yearly -5` exit code != 0 com `"Value must be positive."`.
- [ ] CLI output em **inglês hardcoded** (convenção admin); não passa pela camada i18n.
- [ ] `polaris market` sem subcomando exibe help (`no_args_is_help=True`).

**Tools (chat — integração via grupo `system`):**

- [ ] `polaris/tools/system.py::get_tools(...)` inclui `get_market_rates` e `update_market_rate` na lista retornada (verificável: `assert any(t.name == "get_market_rates" for t in tools)`).
- [ ] `_get_market_rates(GetMarketRatesInput())` retorna `Result.from_ok({"rates": [...]})` com 4 entries em DB pós-bootstrap. Cada entry tem `key`, `value` (string), `unit`, `updated_at` (ISO 8601).
- [ ] `_update_market_rate(UpdateMarketRateInput(key="cdi_yearly", value=Decimal("13.0")))` retorna `Result.from_ok({"key": "cdi_yearly", "value": "13.0", "unit": "%/year", "updated_at": "..."})`.
- [ ] `_update_market_rate(UpdateMarketRateInput(key="foo", value=Decimal("5")))` retorna `Result.from_error(ResultCode.NOT_FOUND, ...)` com `retry_hint` listando keys conhecidas.
- [ ] `_update_market_rate(UpdateMarketRateInput(key="cdi_yearly", value=Decimal("0")))` é rejeitado pela validação Pydantic (`gt=0`) **antes** do service — retorna `Result.from_error(ResultCode.INVALID_ARGS, ...)` via path do dispatcher (feature 33), ou levanta `ValidationError` capturada pela camada de tool dispatch. Convenção a seguir: a do dispatcher 33 (já estabelecida).
- [ ] Não exige confirmação (`update_market_rate` é write aditivo, não destrutivo conforme tools.md §5).

**Slice DDD:**

- [ ] `polaris/market/` segue layout DDD incremental: `domain/<entity>.py`, `repository.py`, `service.py`, `mapper.py`. `domain/services/` **não** é criado (sem regra cross-entidade).
- [ ] `MarketRate` (entidade) é Python puro — não importa SQLAlchemy, LangChain ou Pydantic.
- [ ] Service não importa `MarketRateModel`.

**Testes:**

- [ ] `tests/integration/market/test_repository.py`: upsert respeita unique constraint; `list_all` ordenado; `get` retorna None em key inexistente.
- [ ] `tests/integration/market/test_service.py`: `update_rate` em key conhecida; `UnknownMarketRateError` em key desconhecida; `InvalidMarketRateValueError` em value não-positivo; `bootstrap_defaults` idempotente (rodar 2x → mesmas 4 linhas).
- [ ] `tests/integration/market/test_bootstrap_migration.py`: aplicar migration → 4 linhas com defaults exatos; aplicar migration 2x → ainda 4 linhas, valores intactos; downgrade → 0 linhas.
- [ ] `tests/integration/market/test_cli.py`: usa `CliRunner`. Cobre `show`, `show` em DB vazio, `set` ok, `set` com key inválida, value não-numérico, value negativo.
- [ ] `tests/integration/market/test_tools.py`: cobre os 2 tool entrypoints (sucesso + erros).
- [ ] LLM **não é tocado** em nenhum teste — esta feature é DB + CLI + tool plumbing, sem chamadas ao LLM.

---

## Fora do Escopo

- Agente Investimentos — feature 57. Aqui apenas garantimos que o `MarketRateRepository.list_all` está disponível para o snapshot (53) e a tool list para o orquestrador (33/39).
- Demais system tools (`get_locale`, `set_locale`, `get_llm_config`, `get_llm_stats`, `get_system_status`, `export_data`) — feature 39.
- Feed automático de taxas via API externa — explicitamente **fora do MVP** (PRD §6.2.3: "Sem APIs externas no MVP").
- Histórico de alterações de market_rate — não há tabela de histórico no MVP; cada update sobrescreve `value` e atualiza `updated_at`.
- Confirmação destrutiva — `update_market_rate` é aditivo, não exige confirmação (tools.md §5).
- i18n na CLI — convenção é inglês hardcoded para admin (feature 16 estabelece o padrão).
