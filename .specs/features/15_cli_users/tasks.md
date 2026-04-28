# Tasks — Feature 15: cli_users

## Antes de Começar

Leia antes de escrever qualquer linha:

- `.specs/features/15_cli_users/spec.md`
- `CLAUDE.md`:
  - "Camadas — controller / service / domain / repository" — CLI = controller; abre sessão e comita
  - "DDD incremental" — slice CRUD simples; entidade magra com mapper + repo + service
  - "Convenções de código / SQLAlchemy 2.x declarativo" — `Mapped[T]`, `mapped_column`, `default + server_default`
  - "Convenções de código / Estilo" — output da CLI **hardcoded em inglês** (não traduzir)
  - "Convenções de código / Alembic" — `op.create_table`, `render_as_batch=True` (já configurado)
  - "Upsert é regra" — `add` usa `upsert_returning` para idempotência
- `.specs/prd.md` [§7.5.6.1 Gestão de usuários autorizados](../../prd.md#7561-gestão-de-usuários-autorizados)
- `.specs/prd.md` [§7.5.6.7 Persistência e precedência](../../prd.md#7567-persistência-e-precedência-de-configuração) — DB > env
- `.specs/prd.md` [§7.5.3 Controle de acesso em runtime](../../prd.md#753-controle-de-acesso-em-runtime) — bootstrap mode preservado quando DB e env vazios
- `.specs/schema.md` — seção `authorized_user` é a fonte canônica da nova tabela
- `polaris/db/models/__init__.py` (feature 03) — onde re-exportar o novo Model
- `polaris/db/upsert.py` (feature 04) — `upsert_returning` consumido pelo `repo.add`
- `polaris/db/mapper.py` (feature 03) — mapper genérico subclassado
- `polaris/cards/` (slice exemplar) — referência viva do padrão
- `polaris/bot/gateway.py` (feature 08) — função a ser modificada
- `polaris/cli/main.py` (features 00/06) — onde registrar `app.add_typer(users_app, name="users")`
- `migrations/env.py`, `migrations/versions/0001_initial_schema.py` (feature 03) — entender padrão de migration
- `tests/integration/db/test_alembic_drift.py` (feature 03) — drift check existente que vai cobrir nova tabela
- `.specs/state.md` — confirma deps `03`, `04`, `08`

Não ler:

- Specs de features 16/17 — independentes desta na implementação.

---

## Plano de Execução

TDD aplica. Escopo grande mas coeso. **Quatro grupos** — Grupos 2/3 podem rodar em paralelo após Grupo 1, mas como modificam pastas próximas (db, users, bot, cli) e arquivos compartilhados (`polaris/db/models/__init__.py`, `polaris/cli/main.py`), prefere-se **3 grupos sequenciais** para evitar merge conflicts em arquivo compartilhado:

- **Grupo 1 — testes** (sequencial, **pausa para aprovação**): todos os arquivos de teste. Pausa.
- **Grupo 2 — schema + slice + repo + service** (após aprovação): `.specs/schema.md`, model, migração, domain, mapper, repository, service.
- **Grupo 3 — CLI + gateway** (após Grupo 2 verde): subcomandos CLI + modificação do gateway.

---

### Grupo 1 — Testes (um agente)

**Tarefa:** escrever todos os arquivos de teste sem implementar nada de produção.

1. Estrutura:
   - `tests/unit/users/__init__.py`, `tests/integration/users/__init__.py`, `tests/integration/cli/__init__.py` (se ainda não existir).

2. `tests/unit/users/test_authorized_user_domain.py`:
   - `test_valid_construction` (com `id=None`, `id=1`, `label=None`, `label="phone"`).
   - `test_telegram_user_id_must_be_positive` (`0`, `-1` → `ValueError`).

3. `tests/integration/users/test_authorized_user_repository.py`:
   - Fixture `integration_db_session`.
   - `test_list_all_empty`, `test_add_creates_row`, `test_add_idempotent_updates_label`, `test_remove_existing_returns_true`, `test_remove_nonexistent_returns_false`, `test_list_ids_returns_telegram_ids_in_order`, `test_find_by_telegram_id_existing`, `test_find_by_telegram_id_missing_returns_none`, `test_repository_does_not_commit`, `test_repository_returns_entity_not_model`.

4. `tests/integration/users/test_authorized_user_service.py`:
   - Spy / patch em métodos do repo; verificar delegação.
   - `test_service_does_not_import_model` (grep no arquivo).

5. `tests/integration/cli/test_cli_users.py`:
   - Importar `from typer.testing import CliRunner` e `from polaris.cli.main import app`.
   - Fixture `_cli_db(tmp_path, monkeypatch)`:
     - `monkeypatch.setenv("DATA_DIR", str(tmp_path))`; `monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "x")`; `monkeypatch.setenv("LLM_API_KEY", "x")`; etc.
     - Limpar `get_settings.cache_clear()`.
     - Rodar `alembic upgrade head` apontando para `tmp_path/polaris.sqlite`.
   - Cada teste invoca via `runner = CliRunner(); result = runner.invoke(app, [...])`.
   - Casos: list_empty, add_persists, add_then_list_shows_user, remove_existing, remove_nonexistent_idempotent, add_invalid_id_arg, subcommand_does_not_run_migrations (patchar `polaris.db.startup.run_startup_migrations` como spy).

6. `tests/integration/bot/test_gateway_db_precedence.py`:
   - Reusar fixture `_cli_db` (ou similar) que monta DB efêmero + `get_session` apontado a ele.
   - Helper `_persist_authorized(session, telegram_user_id, label=None)` que chama `AuthorizedUserService.add`.
   - Casos: db_only, env_only, both_empty_bootstrap, db_overrides_env, db_failure_falls_back_to_env (patchar `AuthorizedUserService.list_ids` para raise).

7. `tests/integration/db/test_alembic_drift_authorized_user.py` (ou estender existente):
   - `compare_metadata` após upgrade `head` retorna diff vazio para a nova tabela.

8. Convenções:
   - **Sem hit em LLM** (esta feature não usa LLM).
   - **Sem hit em Telegram real** — gateway tests usam `Update` mock.
   - Reset de `get_settings.cache_clear()` entre testes.
   - **Drift test**: configurar `cfg.set_main_option("sqlalchemy.url", url_efêmero)`; rodar `command.upgrade(cfg, "head")`; usar `MigrationContext` + `compare_metadata` para confirmar zero diff.

9. **Parar após criar testes.** Aguardar aprovação.

---

### Grupo 2 — Schema + slice (um agente, após aprovação)

**Tarefa:** implementar tabela, migração, slice DDD `polaris/users/`.

1. `polaris/db/models/authorized_user.py`:
   ```python
   from datetime import datetime

   from sqlalchemy import BigInteger, DateTime, Integer, String, UniqueConstraint, func
   from sqlalchemy.orm import Mapped, mapped_column

   from polaris.db.base import Base


   class AuthorizedUserModel(Base):
       __tablename__ = "authorized_user"

       id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
       telegram_user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
       label: Mapped[str | None] = mapped_column(String, nullable=True)
       created_at: Mapped[datetime] = mapped_column(
           DateTime(timezone=True),
           nullable=False,
           server_default=func.current_timestamp(),
       )

       __table_args__ = (
           UniqueConstraint("telegram_user_id", name="uq_authorized_user_telegram_user_id"),
       )
   ```

2. `polaris/db/models/__init__.py` — re-export `AuthorizedUserModel`.

3. `migrations/versions/0002_authorized_user.py`:
   ```python
   """authorized_user table

   Revision ID: 0002
   Revises: 0001
   Create Date: 2026-04-28
   """
   import sqlalchemy as sa
   from alembic import op

   revision = "0002"
   down_revision = "0001"
   branch_labels = None
   depends_on = None


   def upgrade() -> None:
       op.create_table(
           "authorized_user",
           sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
           sa.Column("telegram_user_id", sa.BigInteger(), nullable=False),
           sa.Column("label", sa.String(), nullable=True),
           sa.Column(
               "created_at",
               sa.DateTime(timezone=True),
               nullable=False,
               server_default=sa.func.current_timestamp(),
           ),
           sa.UniqueConstraint("telegram_user_id", name="uq_authorized_user_telegram_user_id"),
       )


   def downgrade() -> None:
       op.drop_table("authorized_user")
   ```

4. Slice `polaris/users/`:

   `polaris/users/domain/__init__.py` (vazio).
   `polaris/users/domain/authorized_user.py`:
   ```python
   from dataclasses import dataclass
   from datetime import datetime


   @dataclass
   class AuthorizedUser:
       telegram_user_id: int
       created_at: datetime
       id: int | None = None
       label: str | None = None

       def __post_init__(self) -> None:
           if self.telegram_user_id <= 0:
               raise ValueError("telegram_user_id must be positive")
   ```

   `polaris/users/mapper.py`:
   ```python
   from polaris.db.mapper import Mapper
   from polaris.db.models.authorized_user import AuthorizedUserModel
   from polaris.users.domain.authorized_user import AuthorizedUser


   class AuthorizedUserMapper(Mapper[AuthorizedUserModel, AuthorizedUser]):
       model = AuthorizedUserModel
       entity = AuthorizedUser
   ```

   `polaris/users/repository.py`:
   ```python
   from sqlalchemy import delete, select
   from sqlalchemy.orm import Session

   from polaris.db.models.authorized_user import AuthorizedUserModel
   from polaris.db.upsert import upsert_returning
   from polaris.users.domain.authorized_user import AuthorizedUser
   from polaris.users.mapper import AuthorizedUserMapper


   class AuthorizedUserRepository:
       def __init__(self, session: Session) -> None:
           self._session = session

       def list_all(self) -> list[AuthorizedUser]:
           rows = self._session.execute(
               select(AuthorizedUserModel).order_by(AuthorizedUserModel.created_at)
           ).scalars().all()
           return [AuthorizedUserMapper.to_entity(row) for row in rows]

       def list_ids(self) -> list[int]:
           rows = self._session.execute(
               select(AuthorizedUserModel.telegram_user_id).order_by(AuthorizedUserModel.created_at)
           ).all()
           return [row[0] for row in rows]

       def find_by_telegram_id(self, telegram_user_id: int) -> AuthorizedUser | None:
           row = self._session.execute(
               select(AuthorizedUserModel).where(
                   AuthorizedUserModel.telegram_user_id == telegram_user_id
               )
           ).scalar_one_or_none()
           if row is None:
               return None
           return AuthorizedUserMapper.to_entity(row)

       def add(self, telegram_user_id: int, label: str | None = None) -> AuthorizedUser:
           row = upsert_returning(
               self._session,
               AuthorizedUserModel,
               conflict_columns=["telegram_user_id"],
               values={"telegram_user_id": telegram_user_id, "label": label},
               update_columns=["label"],
           )
           return AuthorizedUserMapper.to_entity(row)

       def remove(self, telegram_user_id: int) -> bool:
           result = self._session.execute(
               delete(AuthorizedUserModel).where(
                   AuthorizedUserModel.telegram_user_id == telegram_user_id
               )
           )
           return (result.rowcount or 0) > 0
   ```

   `polaris/users/service.py`:
   ```python
   from sqlalchemy.orm import Session

   from polaris.users.domain.authorized_user import AuthorizedUser
   from polaris.users.repository import AuthorizedUserRepository


   class AuthorizedUserService:
       def __init__(self, session: Session) -> None:
           self._repo = AuthorizedUserRepository(session)

       def list_all(self) -> list[AuthorizedUser]:
           return self._repo.list_all()

       def list_ids(self) -> list[int]:
           return self._repo.list_ids()

       def find_by_telegram_id(self, telegram_user_id: int) -> AuthorizedUser | None:
           return self._repo.find_by_telegram_id(telegram_user_id)

       def add(self, telegram_user_id: int, label: str | None = None) -> AuthorizedUser:
           return self._repo.add(telegram_user_id, label)

       def remove(self, telegram_user_id: int) -> bool:
           return self._repo.remove(telegram_user_id)
   ```

   `polaris/users/__init__.py`:
   ```python
   from polaris.users.domain.authorized_user import AuthorizedUser
   from polaris.users.mapper import AuthorizedUserMapper
   from polaris.users.repository import AuthorizedUserRepository
   from polaris.users.service import AuthorizedUserService

   __all__ = [
       "AuthorizedUser",
       "AuthorizedUserMapper",
       "AuthorizedUserRepository",
       "AuthorizedUserService",
   ]
   ```

5. Validar parcialmente:
   - `pytest tests/unit/users tests/integration/users tests/integration/db -v` — passam.
   - Drift test passa.
   - Outros testes (CLI, gateway DB precedence) ainda falham — esperado.

---

### Grupo 3 — CLI + gateway (mesmo agente do Grupo 2 ou outro, após Grupo 2 verde)

**Tarefa:** implementar subcomandos da CLI e modificar o gateway até todos os testes passarem.

1. `polaris/cli/users.py`:
   ```python
   import typer

   from polaris.db.engine import get_session
   from polaris.users.service import AuthorizedUserService

   users_app = typer.Typer(no_args_is_help=True, add_completion=False, help="Manage authorized Telegram users.")


   @users_app.command("list")
   def users_list() -> None:
       """List authorized Telegram users."""
       with get_session() as session:
           rows = AuthorizedUserService(session).list_all()
       if not rows:
           typer.echo("no authorized users in DB")
           return
       for row in rows:
           label = row.label or "-"
           typer.echo(
               f"telegram_user_id={row.telegram_user_id} label={label} "
               f"created_at={row.created_at.isoformat()}"
           )


   @users_app.command("add")
   def users_add(
       telegram_user_id: int = typer.Argument(..., help="Telegram user id (numeric)."),
       label: str | None = typer.Option(None, "--label", help="Optional label (e.g., device name)."),
   ) -> None:
       """Authorize a Telegram user id."""
       with get_session() as session:
           AuthorizedUserService(session).add(telegram_user_id, label)
           session.commit()
       suffix = f" ({label})" if label else ""
       typer.echo(f"authorized telegram_user_id={telegram_user_id}{suffix}")


   @users_app.command("remove")
   def users_remove(
       telegram_user_id: int = typer.Argument(..., help="Telegram user id (numeric)."),
   ) -> None:
       """Revoke authorization for a Telegram user id."""
       with get_session() as session:
           removed = AuthorizedUserService(session).remove(telegram_user_id)
           session.commit()
       if removed:
           typer.echo(f"removed telegram_user_id={telegram_user_id}")
       else:
           typer.echo(f"telegram_user_id={telegram_user_id} was not authorized")
   ```

2. Modificar `polaris/cli/main.py`:
   ```python
   from polaris.cli.users import users_app
   ...
   app.add_typer(users_app, name="users")
   ```
   Adicionar comentário inline no callback `root` documentando que subcomandos administrativos não disparam `run_startup_migrations()`.

3. Modificar `polaris/bot/gateway.py`:
   ```python
   from loguru import logger
   from telegram import Update

   from polaris.config import get_settings
   from polaris.db.engine import get_session
   from polaris.users.service import AuthorizedUserService


   def is_authorized(telegram_user_id: int, authorized_ids: list[int]) -> bool:
       if not authorized_ids:
           return False
       return telegram_user_id in authorized_ids


   def _resolve_authorized_ids() -> list[int]:
       try:
           with get_session() as session:
               db_ids = AuthorizedUserService(session).list_ids()
       except Exception as exc:  # noqa: BLE001 — fallback to env on DB failure
           logger.error("authorized users resolve failed: {}", exc)
           db_ids = []
       if db_ids:
           return db_ids
       return list(get_settings().authorized_telegram_ids)


   def authorize_or_log(update: Update) -> bool:
       user = update.effective_user
       if user is None:
           return False
       authorized = _resolve_authorized_ids()
       if not authorized:
           logger.info(
               "[BOOTSTRAP] mensagem recebida de telegram_user_id={} — adicione esse ID em "
               "AUTHORIZED_TELEGRAM_IDS pra autorizar",
               user.id,
           )
           return False
       if user.id in authorized:
           return True
       logger.warning("unauthorized telegram_user_id={} ignored", user.id)
       return False
   ```

4. Validar tudo:
   - `pytest` — suíte completa passa.
   - `ruff check polaris tests` — limpo.
   - Smoke manual:
     - `polaris users list` em DB vazio → `"no authorized users in DB"`.
     - `polaris users add 12345 --label phone` → `"authorized ..."`.
     - `polaris users list` mostra a row.
     - `polaris users remove 12345` → `"removed ..."`.

**Convenções obrigatórias:**

- Código em inglês.
- Output da CLI em inglês (não traduzir).
- **Subcomando `users`** **não** dispara `run_startup_migrations()` — comentário no callback `root` documenta.
- **Gateway DB > env** com fallback resiliente — falha de DB cai em env, registra log.
- Repository usa `upsert_returning` em `add` (idempotente).
- Sem `try/except` capturando demais — só o boundary do `_resolve_authorized_ids` (decisão arquitetural justifica via comentário).

---

## Condição de Conclusão

- Todos os critérios de aceitação do `spec.md` satisfeitos.
- `pytest` (suíte completa) passa.
- `ruff check polaris tests` passa.
- `alembic upgrade head` aplica migração 0002 sem erro; `alembic downgrade -1` reverte.
- `.specs/schema.md` contém `authorized_user` no índice e na seção de tabelas.
- Smoke manual confirma 3 caminhos do gateway (DB-only, env-only, bootstrap).
- Atualizar `.specs/state.md`: setar `15_cli_users` para `concluida`.
- Registrar em `.specs/notes.md`:
  - Tabela `authorized_user` adicionada na migração 0002 — primeira migração além da inicial.
  - Precedência DB > env confirmada via integration test; falha de DB cai em env (best-effort).
  - Subcomando `users` documentado como administrativo: não roda auto-migrate (gating conforme feature 06).
  - Padrão `with get_session() as session: ...; session.commit()` no boundary CLI replica o padrão do scheduler exemplo do CLAUDE.md.
