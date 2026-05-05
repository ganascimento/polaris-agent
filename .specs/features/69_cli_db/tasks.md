# Tasks — Feature 69: cli_db

## Antes de Começar

Leia antes de escrever qualquer linha:

- `.specs/features/69_cli_db/spec.md`
- `CLAUDE.md`:
  - "Camadas — controller / service / domain / repository" — CLI = controller; helpers em `polaris/db/maintenance.py` (infra)
  - "Convenções de código / Estilo" — output da CLI **hardcoded em inglês**
  - "Convenções de código / Defensive programming" — checagem de fronteira (path existe, banco existe) explícita
  - "Convenções de código / Alembic" — `op.create_table` etc. (não aplicável aqui — feature não cria migration)
  - "Executando ações com cuidado" — operações irreversíveis pedem confirmação
- `.specs/prd.md` [§7.5.6.6 Manutenção](../../prd.md#7566-manutenção) — comandos canônicos
- `.specs/prd.md` [§7.5.4 Persistência e migrations](../../prd.md#754-persistência-e-migrations) — layout `/data/backups/`, política de 10 backups pré-migrate
- `polaris/db/startup.py` (feature 06) — `run_startup_migrations`, `_make_pre_migrate_backup`, `_rotate_backups`, `_alembic_config` — funções a serem **movidas** para `polaris/db/maintenance.py`
- `tests/integration/db/test_startup_migration.py` (feature 06) — não quebrar; provavelmente importa de `polaris.db.startup`; após refactor reapontar imports se necessário (idealmente o `startup.py` re-exporta para retrocompatibilidade no namespace)
- `polaris/cli/users.py` (feature 15) e `polaris/cli/llm.py` (feature 16) — padrões de Typer admin
- `polaris/cli/main.py` — onde registrar `app.add_typer(db_app, name="db")`
- `migrations/env.py`, `migrations/versions/0001_initial_schema.py` — entender padrão Alembic
- `tools.md` linha 96 — protocolo de confirmação para tools destrutivas (referência conceitual; CLI usa `typer.confirm` em vez do envelope de tool)
- `.specs/notes.md` — Padrões reutilizáveis: "Subcomandos administrativos da CLI não disparam `run_startup_migrations`"
- `.specs/state.md` — confirma deps `03`, `06`

Não ler:

- Specs de features 67/68 — independentes na implementação.
- `polaris/llm/`, `polaris/debate/` etc. — esta feature é DB-maintenance, não LLM.

---

## Plano de Execução

TDD aplica. **Três grupos sequenciais** por causa do refactor compartilhado em `polaris/db/startup.py`:

- **Grupo 1 — testes** (sequencial, **pausa para aprovação**): integration helpers de `maintenance.py` + integration CLI dos 4 sub-comandos.
- **Grupo 2 — refactor + helpers** (após aprovação): mover funções de `startup.py` para `maintenance.py`, criar `manual_backup`, `restore_from`, `rollback_one`. Garantir que testes do feature 06 continuam passando.
- **Grupo 3 — CLI + registro** (após Grupo 2 verde): criar `polaris/cli/db.py` com os 4 comandos e registrar em `main.py`.

Sem paralelização: refactor antes de helpers, helpers antes de CLI.

---

### Grupo 1 — Testes (um agente)

**Tarefa:** escrever todos os testes sem implementar produção.

1. Estrutura:
   - `tests/integration/db/__init__.py` já existe.
   - `tests/integration/cli/__init__.py` já existe.

2. `tests/integration/db/test_maintenance.py`:
   - Fixture `_data_dir(tmp_path, monkeypatch)`:
     - `monkeypatch.setenv("DATA_DIR", str(tmp_path))`; `monkeypatch.setenv("TELEGRAM_BOT_TOKEN","x")`; `monkeypatch.setenv("LLM_API_KEY","x")`.
     - `from polaris.config import get_settings; get_settings.cache_clear()`.
     - Yield + cleanup.
   - Fixture `_migrated_db(_data_dir)` que roda `alembic upgrade head` em `tmp_path/polaris.sqlite` via `Config("alembic.ini") + set_main_option("sqlalchemy.url", f"sqlite:///{tmp_path/'polaris.sqlite'}")`.
   - Casos:
     - `test_manual_backup_creates_file_with_manual_prefix`: usa `_migrated_db`; `path = manual_backup()`; `path.exists()`; `path.parent == tmp_path/"backups"`; `path.name.startswith("manual-")`; `path.suffix == ".sqlite"`.
     - `test_manual_backup_raises_when_db_missing`: usa só `_data_dir` (sem migração); `manual_backup()` → `FileNotFoundError`.
     - `test_manual_backup_creates_backups_dir_if_missing`: apaga `tmp_path/"backups"` se existir; chamar `manual_backup()`; `backups_dir.is_dir()`.
     - `test_restore_from_replaces_db_and_creates_pre_restore`:
       - Criar backup1 via `manual_backup()`.
       - Modificar DB: `with get_session() as s: s.add(LLMUsageModel(...)); s.commit()`.
       - `pre_restore = restore_from(backup1)`; `pre_restore.exists()`; `pre_restore.name.startswith("pre-restore-")`.
       - Após restore, novo `get_session` mostra que a row inserida sumiu.
     - `test_restore_from_raises_when_source_missing`: `restore_from(tmp_path/"missing.sqlite")` → `FileNotFoundError`.
     - `test_restore_from_handles_missing_current_db`: criar source via `manual_backup()`, depois `(tmp_path/"polaris.sqlite").unlink()`; `pre_restore = restore_from(source)`; `pre_restore is None`; `(tmp_path/"polaris.sqlite").exists()`.
     - `test_rollback_one_creates_pre_rollback_and_downgrades`:
       - Usa `_migrated_db` (head = revisão mais recente — por exemplo `0008` no momento).
       - Capturar revisão atual via `MigrationContext.configure(connection).get_current_revision()`.
       - `path = rollback_one()`; `path.exists()`; `path.name.startswith("pre-rollback-")`.
       - Capturar revisão pós-downgrade; deve ser != revisão original (uma a menos na cadeia).
     - `test_rollback_one_raises_when_db_missing`: só `_data_dir`; `rollback_one()` → `FileNotFoundError`.

3. `tests/integration/cli/test_cli_db.py`:
   - Fixture `_cli_db_env(tmp_path, monkeypatch)`:
     - `monkeypatch.setenv("DATA_DIR", str(tmp_path))`; envs falsos.
     - `get_settings.cache_clear()` antes/depois.
     - `alembic upgrade head` em `tmp_path/polaris.sqlite` (mesmo padrão dos integration anteriores).
   - Helper `_make_backup_file(tmp_path)` que chama `polaris.db.maintenance.manual_backup()` e retorna o path resultante.
   - Casos (todos com `runner = CliRunner()`):
     - `test_db_migrate_idempotent_when_at_head`: `runner.invoke(app, ["db","migrate"])`; exit 0; output contém `database migrated to head`. `(tmp_path/"backups")` contém `pre-migrate-*.sqlite`.
     - `test_db_migrate_propagates_failure`: `monkeypatch.setattr("polaris.cli.db.run_startup_migrations", lambda: (_ for _ in ()).throw(RuntimeError("oops")))`; `runner.invoke(app,["db","migrate"])`; exit 1; stderr/output contém `migration failed: oops`.
     - `test_db_backup_writes_manual_file`: `runner.invoke(app, ["db","backup"])`; exit 0; output `backup created: <path>`; `path` extraído da saída existe.
     - `test_db_backup_db_missing`: deletar `polaris.sqlite`; `runner.invoke(app,["db","backup"])`; exit 1; stderr contém `database not found`.
     - `test_db_rollback_aborts_without_confirmation`: `runner.invoke(app,["db","rollback"], input="\n")`; exit 0; output contém `aborted`. DB ainda em revisão original (`MigrationContext` confirma).
     - `test_db_rollback_with_yes_skips_confirmation`: `runner.invoke(app,["db","rollback","--yes"])`; exit 0; output contém `rolled back`. Existe `pre-rollback-*.sqlite`.
     - `test_db_rollback_y_short_alias`: `runner.invoke(app,["db","rollback","-y"])`; idem.
     - `test_db_rollback_propagates_failure`: `monkeypatch.setattr("polaris.cli.db.rollback_one", lambda: (_ for _ in ()).throw(RuntimeError("boom")))`; `--yes`; exit 1; output contém `rollback failed:` e `restore via 'polaris db restore`.
     - `test_db_restore_aborts_without_confirmation`: `backup1 = _make_backup_file(tmp_path)`; `runner.invoke(app,["db","restore",str(backup1)], input="\n")`; exit 0; output `aborted`. DB inalterado.
     - `test_db_restore_with_yes_replaces_db`: same setup; `runner.invoke(app,["db","restore",str(backup1),"--yes"])`; exit 0; output contém `database restored`. `pre-restore-*.sqlite` existe.
     - `test_db_restore_missing_file_exits_1`: `runner.invoke(app,["db","restore","/tmp/does-not-exist.sqlite","--yes"])`; exit 1; stderr `backup file not found`.
     - `test_db_subcommand_does_not_run_migrations_via_callback`:
       - `spy = MagicMock(); monkeypatch.setattr("polaris.db.startup.run_startup_migrations", spy)`.
       - `runner.invoke(app,["db","backup"])`; exit 0; `assert spy.call_count == 0`.
       - **Para `db migrate`**: testar que `polaris.cli.db.run_startup_migrations` (re-exportada / referência local) é chamada **explicitamente** dentro do comando, mas o callback raiz **não** chama.

4. Convenções:
   - `_reset_for_tests` do `BudgetGate` não é necessário aqui (feature não toca budget).
   - `get_settings.cache_clear()` é mandatório entre testes.
   - Sempre passar `--yes` para fluxos automatizados, ou `input="\n"` para rejeitar prompt.
   - `MigrationContext.configure(...).get_current_revision()` é o jeito canônico de inspecionar revisão atual.

5. **Parar após criar testes.** Aguardar aprovação.

---

### Grupo 2 — Refactor + helpers (um agente, após aprovação)

**Tarefa:** mover plumbing de `startup.py` pra `maintenance.py` e adicionar os 3 helpers novos. **Garantir que testes existentes da feature 06 continuam passando.**

1. Criar `polaris/db/maintenance.py`:

   ```python
   import shutil
   from datetime import datetime, timezone
   from pathlib import Path

   from alembic import command
   from alembic.config import Config
   from loguru import logger

   from polaris.config import get_settings


   def _alembic_config(database_url: str) -> Config:
       cfg = Config("alembic.ini")
       cfg.set_main_option("sqlalchemy.url", database_url)
       return cfg


   def _make_backup(db_path: Path, backups_dir: Path, prefix: str) -> Path:
       backups_dir.mkdir(parents=True, exist_ok=True)
       ts = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
       dest = backups_dir / f"{prefix}{ts}.sqlite"
       shutil.copy2(db_path, dest)
       logger.info("{}backup created: {}", prefix, dest)
       return dest


   def _rotate_backups(backups_dir: Path, prefix: str, keep: int) -> list[Path]:
       if not backups_dir.exists():
           return []
       candidates = sorted(
           backups_dir.glob(f"{prefix}*.sqlite"),
           key=lambda p: p.stat().st_mtime,
           reverse=True,
       )
       if len(candidates) <= keep:
           return []
       to_delete = candidates[keep:]
       for path in to_delete:
           path.unlink()
       logger.info("rotated backups: kept {}, deleted {}", keep, len(to_delete))
       return to_delete


   def manual_backup() -> Path:
       settings = get_settings()
       db_path = settings.data_dir / "polaris.sqlite"
       if not db_path.exists():
           raise FileNotFoundError(f"database not found at {db_path}")
       backups_dir = settings.data_dir / "backups"
       return _make_backup(db_path, backups_dir, prefix="manual-")


   def restore_from(source: Path) -> Path | None:
       if not source.exists() or not source.is_file():
           raise FileNotFoundError(f"backup file not found: {source}")
       settings = get_settings()
       db_path = settings.data_dir / "polaris.sqlite"
       backups_dir = settings.data_dir / "backups"
       pre_restore: Path | None = None
       if db_path.exists():
           pre_restore = _make_backup(db_path, backups_dir, prefix="pre-restore-")
       else:
           logger.warning("no current database to back up before restore at {}", db_path)
       shutil.copy2(source, db_path)
       logger.info("database restored from {} (pre-restore backup: {})", source, pre_restore)
       return pre_restore


   def rollback_one() -> Path:
       settings = get_settings()
       db_path = settings.data_dir / "polaris.sqlite"
       if not db_path.exists():
           raise FileNotFoundError(f"database not found at {db_path}")
       backups_dir = settings.data_dir / "backups"
       backup_path = _make_backup(db_path, backups_dir, prefix="pre-rollback-")
       cfg = _alembic_config(settings.database_url)
       logger.info("running alembic downgrade -1")
       try:
           command.downgrade(cfg, "-1")
       except Exception as exc:
           logger.error(
               "alembic downgrade failed: {}; restore via 'polaris db restore {}'",
               exc,
               backup_path,
           )
           raise
       logger.info("alembic downgrade -1 completed")
       return backup_path
   ```

2. Modificar `polaris/db/startup.py` para reusar `maintenance.py`:

   ```python
   from polaris.db.maintenance import _alembic_config, _make_backup, _rotate_backups
   ```

   - Substituir o `_make_pre_migrate_backup` interno por `_make_backup(db_path, backups_dir, prefix="pre-migrate-")`.
   - Manter `run_startup_migrations` como única função pública neste arquivo.
   - **Importante:** se algum teste do feature 06 importava `polaris.db.startup._make_pre_migrate_backup` ou `_rotate_backups`, manter referências de retrocompat via re-export:
     ```python
     # backwards compat for feature 06 tests
     from polaris.db.maintenance import _make_backup as _make_pre_migrate_backup_compat  # noqa
     ```
     Idealmente tests do 06 patcham `polaris.db.startup.<symbol>` — verificar via grep e ajustar `monkeypatch.setattr` se preciso.

3. Validar parcialmente:
   - `pytest tests/integration/db -v` passa, **incluindo** os testes herdados da feature 06.
   - Drift test continua passando.
   - `ruff check polaris/db tests/integration/db` limpo.
   - Testes da CLI (`tests/integration/cli/test_cli_db.py`) ainda falham — esperado.

---

### Grupo 3 — CLI + registro (mesmo agente do Grupo 2 ou outro, após Grupo 2 verde)

**Tarefa:** criar `polaris/cli/db.py` com os 4 comandos e registrar em `main.py`. Suíte completa deve ficar verde.

1. Criar `polaris/cli/db.py`:

   ```python
   from pathlib import Path

   import typer

   db_app = typer.Typer(
       no_args_is_help=True,
       add_completion=False,
       help="Database maintenance operations.",
   )


   @db_app.command("migrate")
   def db_migrate() -> None:
       """Run pending Alembic migrations (alembic upgrade head)."""
       from polaris.db.startup import run_startup_migrations

       try:
           run_startup_migrations()
       except Exception as exc:  # noqa: BLE001 — boundary report
           typer.echo(f"migration failed: {exc}", err=True)
           raise typer.Exit(code=1) from exc
       typer.echo("database migrated to head")


   @db_app.command("rollback")
   def db_rollback(
       yes: bool = typer.Option(False, "--yes", "-y", help="Skip the confirmation prompt."),
   ) -> None:
       """Downgrade by one Alembic revision (alembic downgrade -1)."""
       from polaris.db.maintenance import rollback_one

       if not yes:
           confirmed = typer.confirm(
               "downgrade by one revision (last migration will be reverted)?",
               default=False,
           )
           if not confirmed:
               typer.echo("aborted")
               return
       try:
           backup_path = rollback_one()
       except Exception as exc:  # noqa: BLE001 — boundary report
           typer.echo(
               f"rollback failed: {exc}; restore via 'polaris db restore <pre-rollback path>'",
               err=True,
           )
           raise typer.Exit(code=1) from exc
       typer.echo(f"rolled back one revision (pre-rollback backup: {backup_path})")


   @db_app.command("backup")
   def db_backup() -> None:
       """Create a manual SQLite backup under DATA_DIR/backups/."""
       from polaris.db.maintenance import manual_backup

       try:
           path = manual_backup()
       except FileNotFoundError as exc:
           typer.echo(str(exc), err=True)
           raise typer.Exit(code=1) from exc
       typer.echo(f"backup created: {path}")


   @db_app.command("restore")
   def db_restore(
       file: Path = typer.Argument(..., help="Path to a SQLite backup to restore from."),
       yes: bool = typer.Option(False, "--yes", "-y", help="Skip the confirmation prompt."),
   ) -> None:
       """Restore the database from a backup file (interactive confirmation)."""
       from polaris.db.maintenance import restore_from

       file = file.resolve()
       if not yes:
           confirmed = typer.confirm(
               f"this will REPLACE the current database with {file}. continue?",
               default=False,
           )
           if not confirmed:
               typer.echo("aborted")
               return
       try:
           pre_restore = restore_from(file)
       except FileNotFoundError as exc:
           typer.echo(str(exc), err=True)
           raise typer.Exit(code=1) from exc
       suffix = (
           f" (pre-restore backup: {pre_restore})"
           if pre_restore
           else " (no pre-restore backup: previous DB missing)"
       )
       typer.echo(f"database restored from {file}{suffix}")
   ```

2. Modificar `polaris/cli/main.py`:

   ```python
   from polaris.cli.db import db_app
   ...
   app.add_typer(db_app, name="db")
   ```

   Confirmar comentário de "Admin subcommands ... do not run startup migrations" cobre `db` (com a nuance de que `db migrate` chama `run_startup_migrations` **dentro do próprio comando**, voluntariamente).

3. Validar:
   - `pytest tests/integration/db tests/integration/cli` passa.
   - `pytest` (suíte completa) passa, incluindo testes da feature 06.
   - `ruff check polaris tests` limpo.
   - Smoke manual no devloop:
     - `polaris db backup` cria `manual-*.sqlite`.
     - `polaris db rollback` (em DB de teste) pede confirmação; `n` aborta; `y` rolla pra trás.
     - `polaris db restore <manual-...>` pede confirmação; `y` restaura.
     - `polaris db migrate` reaplica head (idempotente).

**Convenções obrigatórias:**

- Código em inglês.
- Output da CLI em inglês — sem `polaris.i18n`.
- Subcomando `db` **não** dispara `run_startup_migrations()` via callback raiz; só `db migrate` chama explicitamente.
- Operações destrutivas (`rollback`, `restore`) usam `typer.confirm(default=False)` com flag `--yes`.
- `shutil.copy2` (preserva mtime/atime) — não `shutil.copy`.
- Helpers de `maintenance.py` usam `loguru` (nunca `print`).
- Lazy imports (`from polaris.db.startup import run_startup_migrations` dentro da função) — segue padrão de `polaris/cli/llm.py`.

---

## Condição de Conclusão

- Todos os critérios de aceitação do `spec.md` satisfeitos.
- `pytest` (suíte completa) passa, incluindo testes herdados da feature 06.
- `ruff check polaris tests` passa.
- `alembic upgrade head` + `alembic downgrade -1` continuam funcionando via auto-migrate (feature 06).
- Smoke manual confirma os 4 comandos do PRD §7.5.6.6: `migrate`, `rollback`, `backup`, `restore`.
- Atualizar `.specs/state.md`: setar `69_cli_db` para `concluida`.
- Registrar em `.specs/notes.md`:
  - **"Plumbing de migration movida para `polaris/db/maintenance.py`"** — `_make_backup` (genérica), `_rotate_backups`, `_alembic_config` ficam em `maintenance.py` e são reusados por `startup.py` e pelo CLI. Imports antigos `from polaris.db.startup import _make_pre_migrate_backup` precisam atualizar (se houver).
  - **`pre-restore-*` e `pre-rollback-*` não rotacionam no MVP** — apenas `pre-migrate-*` (10) é rotacionado. Frequência de restore/rollback é baixa; revisitar quando aparecer demanda.
  - **`db migrate` ignora `SKIP_AUTO_MIGRATE`** — operador chamou explicitamente. Apenas o boot do container respeita o opt-out.
