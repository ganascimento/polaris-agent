# Tasks — Feature 42: i18n_locale

## Antes de Começar

Leia antes de escrever qualquer linha:

- `.specs/features/42_i18n_locale/spec.md`
- `CLAUDE.md`:
  - "Convenções de código" — código em inglês; texto pro usuário em pt-BR/en-US via camada `i18n/`
  - "DDD incremental" — `i18n/` é orchestration/adapter (`service.py` + helpers + `domain/locale_config.py` mínimo)
  - "Pydantic v2 obrigatório" e "SQLAlchemy 2.x declarativo"
  - "Alembic — `batch_alter_table`" e "render_as_batch=True"
- `.specs/prd.md` [§5.6.4 Localização (i18n)](../../prd.md#564-localização-i18n) e [§7.5.6.3 Localização](../../prd.md#7563-localização)
- `.specs/schema.md` — tabelas singleton já existentes (`llm_config`); padrão de PK fixa
- `.specs/notes.md` — feature 09 (singleton + `updated_at` em values), feature 16 (CLI em inglês), feature 25 (mensagens hardcoded em pt-BR — alvo do refactor), feature 28 (`_COLUMNS_ADDED_LATER`)
- `polaris/db/models/llm_config.py` — modelo do singleton de referência
- `polaris/llm/config_service.py` (ou onde mora `LLMConfigService`) — pattern `load_or_default()` a replicar
- `polaris/cli/main.py`, `polaris/cli/llm.py`, `polaris/cli/users.py` — padrão Typer + add_typer + run_startup_migrations gating
- `polaris/bot/handlers/_messages.py` — alvo do refactor (mensagens em pt-BR)
- `polaris/bot/handlers/file_handler.py`, `polaris/bot/handlers/callback_handler.py` — call sites de `_messages.py` que devem continuar funcionando idênticos
- `polaris/config/settings.py` — campo `locale` + validador
- `migrations/versions/0001_initial_schema.py`, `0002_authorized_user.py`, `0003_credit_card_purchase_category.py` — convenções

Não ler:

- Specs de features 33-41 e 43+ — esta é independente
- Catálogo de alertas (feature 47) — `alert.*` keys aterrissam depois

---

## Plano de Execução

TDD aplica — há lógica de validação, format_map, fallback graceful, persistência singleton, refactor com regressão.

- **Grupo 1 — testes** (sequencial, **pausa para aprovação**): unit + integration + CLI.
- **Grupo 2 — JSONs + translator + domain** (paralelo com 3): catálogo + `t()` + entidade `LocaleConfig`. Sem dep em DB.
- **Grupo 3 — model + migration + repository + service + CLI** (paralelo com 2): `locale_config` table + service + CLI; depende dos catálogos só por nome de locale (`SUPPORTED_LOCALES`); pode importar do grupo 2 quando ambos chegarem ao merge.
- **Grupo 4 — refactor de `_messages.py`** (sequencial, **após** 2 e 3): substitui hardcoded por `t()`; testes da feature 25 continuam verde.

---

### Grupo 1 — Testes (um agente)

**Tarefa:** escrever testes — sem implementar.

1. Estrutura:
   - `tests/unit/i18n/__init__.py` (vazio)
   - `tests/unit/i18n/test_translator.py`
   - `tests/unit/i18n/test_locale_validation.py`
   - `tests/integration/i18n/__init__.py` (vazio)
   - `tests/integration/i18n/test_locale_config_persistence.py`
   - `tests/integration/i18n/test_locale_migration.py`
   - `tests/integration/cli/test_cli_locale.py` (segue padrão dos `test_cli_users.py`/`test_cli_llm.py`)

2. Cobertura conforme spec.md "Tests (unit)" e "Tests (integration)". Pontos específicos:
   - **Translator:** mockar `_load_catalog` em algum teste de cache (verificar carga 1x via call count) ou injetar JSONs reais via `tmp_path` + monkeypatch em `_CATALOG_CACHE`
   - **Set equality dos JSONs:** carregar ambos via `json.loads(Path(...).read_text())` no teste e comparar `keys()`
   - **Service bootstrap:** patchar `Settings(locale="en-US")` na fixture; verificar que `current()` em DB vazio persiste e retorna "en-US"
   - **CLI:** usar `runner = CliRunner()` (Typer pattern); patchar `polaris.db.engine.get_session` para apontar pro `integration_db_session` (ver feature 15/16); verificar exit_code + stdout

3. **Parar após criar testes.** Aguardar aprovação.

---

### Grupo 2 — Catálogo + Translator + Domain (um agente, paralelo com 3, após aprovação)

**Tarefa:** entregar JSONs, função `t()`, e dataclass `LocaleConfig`.

1. Criar `polaris/i18n/locales/pt-BR.json` e `polaris/i18n/locales/en-US.json` com:
   - 11 chaves `category.*` (mapeadas ao `TransactionCategory` enum em `polaris/db/enums.py`)
   - 6 chaves `subscription_subcategory.*` (mapeadas ao `SubscriptionSubcategory`)
   - As chaves `bot.*` listadas em spec.md "Catálogo de chaves" (auditar `polaris/bot/handlers/_messages.py` antes de fixar a lista — manter cobertura 1:1)

2. Criar `polaris/i18n/translator.py`:
   ```python
   import importlib.resources
   import json
   from loguru import logger

   _CATALOG_CACHE: dict[str, dict[str, str]] = {}
   _DEFAULT_LOCALE = "pt-BR"
   SUPPORTED_LOCALES = frozenset({"pt-BR", "en-US"})


   def _load_catalog(locale: str) -> dict[str, str]:
       if locale in _CATALOG_CACHE:
           return _CATALOG_CACHE[locale]
       resource = importlib.resources.files("polaris.i18n.locales").joinpath(f"{locale}.json")
       data = json.loads(resource.read_text(encoding="utf-8"))
       _CATALOG_CACHE[locale] = data
       return data


   def t(key: str, locale: str | None = None, **params: object) -> str:
       from polaris.i18n.service import LocaleConfigService  # lazy to avoid cycle

       effective_locale = locale or LocaleConfigService.current_static()
       if effective_locale not in SUPPORTED_LOCALES:
           logger.warning("i18n unsupported locale={}, falling back to {}", effective_locale, _DEFAULT_LOCALE)
           effective_locale = _DEFAULT_LOCALE
       catalog = _load_catalog(effective_locale)
       template = catalog.get(key)
       if template is None:
           logger.warning("i18n key not found: {} (locale={})", key, effective_locale)
           return key
       try:
           return template.format_map(params)
       except (KeyError, IndexError) as exc:
           logger.warning("i18n missing param for key={}: {}", key, exc)
           return template
   ```
   `LocaleConfigService.current_static()` é classmethod simples que abre sessão própria (ver grupo 3) ou cai em env. Lazy import para evitar ciclo módulo (`service.py` importará `_DEFAULT_LOCALE` / `SUPPORTED_LOCALES`).

3. Criar `polaris/i18n/domain/__init__.py` (vazio) e `polaris/i18n/domain/locale_config.py`:
   ```python
   from dataclasses import dataclass
   from datetime import datetime

   from polaris.i18n.translator import SUPPORTED_LOCALES


   @dataclass
   class LocaleConfig:
       locale: str
       updated_at: datetime | None = None

       def __post_init__(self) -> None:
           if self.locale not in SUPPORTED_LOCALES:
               raise ValueError(f"unsupported locale: {self.locale!r} (valid: {sorted(SUPPORTED_LOCALES)})")
   ```

4. `polaris/i18n/__init__.py`:
   - Re-exportar `t`, `SUPPORTED_LOCALES`, `LocaleConfig` (services vêm depois de juntar com grupo 3)

5. Validar:
   - `pytest tests/unit/i18n -v` passa
   - `ruff check polaris/i18n` passa

---

### Grupo 3 — Model + Migration + Repository + Service + CLI (um agente, paralelo com 2, após aprovação)

**Tarefa:** entregar a tabela `locale_config`, model, repo, service, CLI.

1. Criar `polaris/db/models/locale_config.py`:
   ```python
   from datetime import datetime
   from sqlalchemy import CheckConstraint, DateTime, Integer, String, func
   from sqlalchemy.orm import Mapped, mapped_column

   from polaris.db.base import Base


   class LocaleConfigModel(Base):
       __tablename__ = "locale_config"

       id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1, server_default="1")
       locale: Mapped[str] = mapped_column(String(10), nullable=False)
       updated_at: Mapped[datetime] = mapped_column(
           DateTime(timezone=True),
           nullable=False,
           server_default=func.current_timestamp(),
       )

       __table_args__ = (CheckConstraint("id = 1", name="ck_locale_config_singleton"),)
   ```

2. Criar `migrations/versions/0004_locale_config.py`:
   ```python
   """locale_config singleton table

   Revision ID: 0004
   Revises: 0003
   """

   from collections.abc import Sequence

   import sqlalchemy as sa
   from alembic import op


   revision: str = "0004"
   down_revision: str | Sequence[str] | None = "0003"
   branch_labels = None
   depends_on = None


   def upgrade() -> None:
       op.create_table(
           "locale_config",
           sa.Column("id", sa.Integer(), primary_key=True, server_default="1"),
           sa.Column("locale", sa.String(length=10), nullable=False),
           sa.Column(
               "updated_at",
               sa.DateTime(timezone=True),
               nullable=False,
               server_default=sa.func.current_timestamp(),
           ),
           sa.CheckConstraint("id = 1", name="ck_locale_config_singleton"),
       )


   def downgrade() -> None:
       op.drop_table("locale_config")
   ```
   Sem insert — bootstrap acontece via `LocaleConfigService.load_or_default()`.

3. Criar `polaris/i18n/mapper.py` (`LocaleConfigMapper(Mapper[LocaleConfigModel, LocaleConfig])`) e `polaris/i18n/repository.py` (`LocaleConfigRepository`):
   - Espelhar `polaris/llm/config_repository.py` (feature 09)
   - `save()` usa upsert (`insert().on_conflict_do_update(index_elements=["id"], set_=...)`); passa `updated_at` em `values` (notes.md feature 09)
   - `load() -> LocaleConfig | None` — retorna `None` se vazio

4. Criar `polaris/i18n/service.py`:
   ```python
   from datetime import UTC, datetime
   from sqlalchemy.orm import Session
   from polaris.config.settings import get_settings
   from polaris.db.engine import get_session
   from polaris.i18n.domain.locale_config import LocaleConfig
   from polaris.i18n.repository import LocaleConfigRepository
   from polaris.i18n.translator import SUPPORTED_LOCALES, _DEFAULT_LOCALE


   class LocaleConfigService:
       def __init__(self, session: Session) -> None:
           self._repo = LocaleConfigRepository(session)
           self._session = session

       def load_or_default(self) -> LocaleConfig:
           existing = self._repo.load()
           if existing is not None:
               return existing
           settings_locale = get_settings().locale or _DEFAULT_LOCALE
           config = LocaleConfig(locale=settings_locale, updated_at=datetime.now(UTC))
           self._repo.save(config)
           return config

       def current(self) -> str:
           return self.load_or_default().locale

       def set(self, locale: str) -> None:
           if locale not in SUPPORTED_LOCALES:
               raise ValueError(f"unsupported locale: {locale!r}")
           config = LocaleConfig(locale=locale, updated_at=datetime.now(UTC))
           self._repo.save(config)

       @classmethod
       def current_static(cls) -> str:
           # Used by t() when caller doesn't pass session; opens own session, commits bootstrap if needed.
           with get_session() as session:
               try:
                   service = cls(session)
                   value = service.current()
                   session.commit()
                   return value
               except Exception:
                   session.rollback()
                   raise
   ```
   `current_static()` segue o padrão `owns_session` da feature 10 — abre sessão, commita o bootstrap, retorna string.

5. Criar `polaris/cli/locale.py`:
   ```python
   import typer
   from rich import print as rprint

   from polaris.config.settings import get_settings
   from polaris.db.engine import get_session
   from polaris.i18n.repository import LocaleConfigRepository
   from polaris.i18n.service import LocaleConfigService
   from polaris.i18n.translator import SUPPORTED_LOCALES

   locale_app = typer.Typer(help="Locale configuration commands.")


   @locale_app.command("show")
   def show() -> None:
       with get_session() as session:
           existing = LocaleConfigRepository(session).load()
           if existing is not None:
               rprint(f"locale: {existing.locale} (source: db)")
               return
       env_value = get_settings().locale
       if env_value:
           rprint(f"locale: {env_value} (source: env)")
       else:
           rprint("locale: pt-BR (source: default)")


   @locale_app.command("set")
   def set_(locale: str = typer.Argument(...)) -> None:
       if locale not in SUPPORTED_LOCALES:
           raise typer.BadParameter(
               f"Unsupported locale: {locale}. Supported: {', '.join(sorted(SUPPORTED_LOCALES))}."
           )
       with get_session() as session:
           try:
               LocaleConfigService(session).set(locale)
               session.commit()
           except Exception:
               session.rollback()
               raise
       rprint(f"Locale set to {locale}.")
   ```
   Output em inglês (convenção CLI). Não roda `run_startup_migrations` (CLI admin).

6. Modificar `polaris/cli/main.py`:
   - Adicionar `from polaris.cli.locale import locale_app`
   - `app.add_typer(locale_app, name="locale")` na seção das subapps

7. Modificar `polaris/i18n/__init__.py`:
   - Adicionar re-export de `LocaleConfigService`, `LocaleConfigRepository`, `LocaleConfig`, `t`, `SUPPORTED_LOCALES`

8. Verificar `polaris/config/settings.py`:
   - Garantir campo `locale: str = "pt-BR"` com env var `LOCALE` e validador rejeitando valores fora de `SUPPORTED_LOCALES`. Se já existe, deixar como está; se não, adicionar.

9. Verificar `pyproject.toml`:
   - `[tool.setuptools.package-data]` ou equivalente: incluir `polaris.i18n.locales = ["*.json"]` para que sdist/wheel + Docker COPY puxem os JSONs

10. Validar:
    - `pytest tests/integration/i18n tests/integration/cli/test_cli_locale.py -v` passa
    - `pytest tests/integration/db/test_alembic_drift.py -v` passa (zero diff após 0004)
    - `ruff check polaris migrations` passa

---

### Grupo 4 — Refactor `_messages.py` (um agente, sequencial após 2+3)

**Tarefa:** mover strings hardcoded em `polaris/bot/handlers/_messages.py` para o catálogo i18n e fazer o módulo virar wrapper fino.

1. Auditar `polaris/bot/handlers/_messages.py`:
   - Listar cada função `format_*` / variável de string em pt-BR
   - Atribuir uma chave `bot.<nome>` para cada uma (alinhar com a lista em spec.md "Catálogo de chaves")

2. Para cada string identificada:
   - Adicionar entrada `bot.<nome>` em **ambos** `pt-BR.json` e `en-US.json`
   - Substituir o literal pt-BR por `t("bot.<nome>", **params)`
   - Verificar que parâmetros usados em `.format(...)` continuam expressos como placeholders nomeados (`{count}`, `{description}`, etc.)

3. Mantenha as **assinaturas** das funções helper de `_messages.py` idênticas. Os call sites em `file_handler.py` e `callback_handler.py` não devem mudar.

4. Rodar:
   - `pytest tests/integration/bot tests/unit/bot -v` — feature 25 não pode regredir
   - `pytest` (suíte completa) passa
   - `ruff check polaris tests` passa

5. Nota a registrar em `notes.md`:
   - Toda mensagem em pt-BR de `bot/handlers/_messages.py` foi migrada para `pt-BR.json`. Próximas features que adicionarem mensagem do bot **não hardcoded** em `_messages.py` — adicionam chave em ambos os JSONs e chamam `t()` direto.

**Convenções obrigatórias:**

- Code em inglês; valores dos JSONs são as únicas strings traduzidas
- `loguru` para logs (warnings em chave/param ausente) — sem `print` no caminho hot
- Migration usa `op.create_table` direto (não `Base.metadata.create_all`)
- Service não comita; entrypoint owns UoW (CLAUDE.md)
- `current_static()` segue `owns_session` (notes.md feature 10)

---

## Condição de Conclusão

- Todos os critérios de aceitação do `spec.md` satisfeitos
- `pytest tests/unit/i18n tests/integration/i18n tests/integration/cli/test_cli_locale.py tests/integration/bot tests/integration/db/test_alembic_drift.py` passa
- `pytest` (suíte completa) passa
- `ruff check polaris tests migrations` passa
- Atualizar `.specs/state.md`: `42_i18n_locale` → `concluida`
- Registrar em `.specs/notes.md`:
  - **Feature 42 — `t()` é o único caminho de saída traduzida.** Strings em pt-BR/en-US moram em `polaris/i18n/locales/{pt-BR,en-US}.json`; chaves dot-pathed (`category.*`, `subscription_subcategory.*`, `bot.*`). Logs, prompts do LLM e output da CLI permanecem em inglês hardcoded.
  - **`LocaleConfigService.current_static()`** é o entrypoint do `t()` quando caller não passa locale; segue padrão `owns_session` (notes.md feature 10) — abre sessão, commita bootstrap, retorna string. **Onde aplicar:** features futuras que precisem de locale fora de uma transação (ex.: callback de alerta) usam `current_static()`; dentro de service, instanciam `LocaleConfigService(session)` no entrypoint.
  - **Catálogos têm chaves idênticas** (set equality enforced por test). Adicionar chave nova obriga atualizar ambos os JSONs no mesmo PR.
  - **`bot/handlers/_messages.py`** virou wrapper fino sobre `t()`. Próxima feature (futuras 47, 48, 64) adiciona suas chaves nos JSONs e chama `t()` direto — sem passar por `_messages.py`.
  - **Migration 0004 cria `locale_config`** — singleton (PK fixa em 1, `CheckConstraint("id = 1")`); bootstrap lazy via service (não inserta na migration).
  - **CLI `polaris locale show`** lê DB primeiro, depois env, depois default — três fontes possíveis indicadas no output. **`set` valida contra `SUPPORTED_LOCALES`** (`{pt-BR, en-US}`); locale inválido falha com `typer.BadParameter`.
