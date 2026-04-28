# Tasks — Feature 06: startup_migration_backup

## Antes de Começar

Leia antes de escrever qualquer linha:

- `.specs/features/06_startup_migration_backup/spec.md`
- `CLAUDE.md` — `run_startup_migrations()` é chamado pelo entrypoint CLI (`cli/`, controller layer); seção "Notas práticas DDD / Transação / Unit of Work" justifica por que o gate de auto-migrate vive aqui e não em service
- `.specs/prd.md` [§7.5.4 Persistência e migrations](../../prd.md#754-persistência-e-migrations) — fonte das regras (10 backups, prefix `pre-migrate-`, opt-out via `SKIP_AUTO_MIGRATE`)
- `.specs/prd.md` [§7.5.6.6 Manutenção](../../prd.md#7566-manutenção) — entender o domínio adjacente (CLI `db backup` usa prefix `manual-`)
- `polaris/config/settings.py` (feature 01) — `Settings.skip_auto_migrate`, `Settings.data_dir`, `Settings.database_url`
- `migrations/env.py`, `alembic.ini`, `migrations/versions/0001_initial_schema.py` (feature 03) — entender o que `alembic.command.upgrade` faz quando chamado programaticamente
- `polaris/observability/logging.py` (feature 05) — entender como o log é emitido
- `.specs/state.md` — confirma deps `03_db_models_alembic`

---

## Plano de Execução

TDD aplica — função tem comportamento determinístico e branches testáveis (skip env, first-boot, rotação, falha de upgrade). Dois grupos sequenciais:

- **Grupo 1 — testes** (sequencial, pausa para aprovação): `tests/integration/db/test_startup_migrations.py`. Pausa.
- **Grupo 2 — implementação** (após aprovação): `polaris/db/startup.py` + `polaris/cli/main.py` (comando `run` stub).

Sem paralelismo útil — escopo contido.

---

### Grupo 1 — Testes (um agente)

**Tarefa:** escrever `tests/integration/db/test_startup_migrations.py` cobrindo cada critério comportamental do spec. Não implementar `run_startup_migrations` ainda.

1. Importar a fixture `integration_db` (e adicionais necessárias) do `tests/integration/conftest.py` (feature 03). Pode ser preciso criar fixture nova: `tmp_data_dir(tmp_path, monkeypatch)` que aponta `Settings.data_dir` para `tmp_path` e limpa `get_settings.cache_clear()`.

2. Casos a cobrir:

   - `test_skip_when_env_set` — setar `SKIP_AUTO_MIGRATE=true` via `monkeypatch.setenv`, limpar cache; chamar `run_startup_migrations()`; assertir que `(tmp_path / "polaris.sqlite").exists() is False` e que `(tmp_path / "backups").exists() is False`.

   - `test_first_boot_no_db_runs_upgrade` — `tmp_path` vazio; chamar `run_startup_migrations()`; verificar `(tmp_path / "polaris.sqlite").exists()`; conectar via SQLAlchemy e usar `inspector` para confirmar que **todas as 17 tabelas** estão criadas; verificar que `(tmp_path / "backups")` existe mas não contém arquivo `pre-migrate-*` (first boot não tem o que backupear).

   - `test_existing_db_creates_backup_then_upgrades` — pré-criar `polaris.sqlite` rodando `command.upgrade(cfg, "base")` (cria só `alembic_version` vazia) ou copiar um arquivo SQLite válido; chamar `run_startup_migrations()`; listar `backups/pre-migrate-*.sqlite` → 1 arquivo; banco upgradeado para `head`.

   - `test_backup_rotation_keeps_10` — pré-criar 12 arquivos `backups/pre-migrate-XXXXXX.sqlite` com mtimes manipulados via `os.utime` (datas espaçadas); rodar `run_startup_migrations()`; contar arquivos `pre-migrate-*.sqlite` resultantes → `== 10`; o mais antigo dos originais foi deletado, o novo (criado nesta chamada) foi mantido.

   - `test_manual_backups_not_rotated` — pré-criar 5 `manual-*.sqlite` + 12 `pre-migrate-*.sqlite`; rodar startup; após: 5 `manual-*.sqlite` intactos; `pre-migrate-*.sqlite` em quantidade 10.

   - `test_upgrade_failure_propagates` — patchar `alembic.command.upgrade` para `raise RuntimeError("simulated alembic failure")`; chamar `run_startup_migrations()`; assertir que `RuntimeError` propaga (`pytest.raises`); verificar que o backup pré-migrate ficou no disco (`backups/pre-migrate-*.sqlite` existe); usar `caplog`/`loguru` capture pra confirmar que a mensagem de erro contém o caminho do backup e a string `polaris db restore`.

   - `test_rotate_helper_handles_fewer_than_keep` — chamar `_rotate_backups(backups_dir, prefix="pre-migrate-", keep=10)` com 3 arquivos no diretório → retorna `[]`, nenhum arquivo deletado.

   - `test_rotate_helper_ignores_other_prefixes` — chamar `_rotate_backups(backups_dir, prefix="pre-migrate-", keep=2)` com 5 `pre-migrate-*` e 5 `manual-*`; após, `manual-*` intactos; `pre-migrate-*` em quantidade 2.

3. Convenções:

   - Capturar logs via `loguru.logger.add(...)` em fixture autouse com `level="DEBUG"` e `format="{message}"`, removendo no teardown — para asserts em mensagens.
   - Não mockar SQLAlchemy nem Alembic em testes de happy-path; mockar `command.upgrade` apenas no caso de falha.
   - Datas de mtime usar `datetime.now() - timedelta(days=N)` mais `os.utime` em segundos.

4. **Parar após criar testes.** Aguardar aprovação.

---

### Grupo 2 — Implementação (um agente, após aprovação)

**Tarefa:** implementar `polaris/db/startup.py` e o comando `run` stub na CLI até todos os testes passarem.

1. Criar `polaris/db/startup.py`:
   ```python
   import shutil
   from datetime import datetime, timezone
   from pathlib import Path

   from alembic import command
   from alembic.config import Config
   from loguru import logger

   from polaris.config import get_settings


   def _make_pre_migrate_backup(db_path: Path, backups_dir: Path) -> Path:
       backups_dir.mkdir(parents=True, exist_ok=True)
       ts = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
       dest = backups_dir / f"pre-migrate-{ts}.sqlite"
       shutil.copy2(db_path, dest)
       logger.info("pre-migrate backup created: {}", dest)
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


   def run_startup_migrations() -> None:
       settings = get_settings()
       if settings.skip_auto_migrate:
           logger.info("auto-migrate skipped via SKIP_AUTO_MIGRATE")
           return

       db_path = settings.data_dir / "polaris.sqlite"
       backups_dir = settings.data_dir / "backups"
       backup_path: Path | None = None

       if db_path.exists():
           backup_path = _make_pre_migrate_backup(db_path, backups_dir)
       else:
           backups_dir.mkdir(parents=True, exist_ok=True)

       cfg = Config("alembic.ini")
       cfg.set_main_option("sqlalchemy.url", settings.database_url)

       logger.info("running alembic upgrade head")
       try:
           command.upgrade(cfg, "head")
       except Exception as exc:
           logger.error(
               "alembic upgrade failed: {}; restore via 'polaris db restore {}' and downgrade the image",
               exc,
               backup_path,
           )
           raise
       logger.info("alembic upgrade head completed")

       _rotate_backups(backups_dir, prefix="pre-migrate-", keep=10)
   ```

2. Modificar `polaris/cli/main.py`:
   - Adicionar comando `run`:
     ```python
     @app.command("run")
     def run_command():
         """Start the Polaris service: auto-migrate then run bot + scheduler."""
         from polaris.db.startup import run_startup_migrations
         try:
             run_startup_migrations()
         except Exception:
             raise typer.Exit(code=1)
         logger.info("polaris run: bot and scheduler will start here in features 07/45")
         # Stub: bloquear até SIGINT/SIGTERM. Substituído por loop real nas features 07 e 45.
         import signal
         signal.pause()
     ```
   - Subcomandos administrativos (a serem criados em features `15`, `16`, `42`, `66`, `67`, `68`, `69`) **não** chamam `run_startup_migrations()`. Documentar essa decisão em uma linha no callback do `app`.

3. Validar:
   - `pytest tests/integration/db/test_startup_migrations.py -v` — todos os testes passam.
   - `ruff check polaris tests` passa.
   - Smoke manual: `SKIP_AUTO_MIGRATE=true polaris run` (em ambiente com `.env` preenchido com fakes) emite log de skip e fica vivo até `Ctrl+C`.

**Convenções obrigatórias:**

- `loguru` para todo log; nunca `print` ou `logging` da stdlib.
- Sem retry no upgrade — se falhou, falhou; rede de segurança é o backup, não retry.
- Sem `try/except` que silencia erro — todos propagam.
- `datetime.now(timezone.utc)` (não `datetime.utcnow`, deprecated no 3.12+).
- Comentário inline em `signal.pause()` é aceitável **uma vez** porque explica que é stub temporário a ser removido pelas features 07/45 — exceção justificada à regra "sem comentários".

---

## Condição de Conclusão

- Todos os critérios de aceitação do `spec.md` satisfeitos.
- `pytest tests/integration/db` (incluindo este teste novo) passa.
- `ruff check polaris tests` passa.
- Atualizar `.specs/state.md`: setar `06_startup_migration_backup` para `concluida`.
- Registrar em `.specs/notes.md` (seção "Decisões de Implementação") que o comando `run` é stub até features 07 e 45 entregarem bot + scheduler reais.
