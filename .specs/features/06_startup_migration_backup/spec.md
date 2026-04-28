# Feature 06 — startup_migration_backup

## Objetivo

Garantir que o container Polaris **sempre suba com o schema na revisão `head`**: no entrypoint, antes de qualquer subcomando "run-the-app" rodar (bot Telegram, scheduler, jobs), o sistema executa `alembic upgrade head` automaticamente — exceto quando `Settings.skip_auto_migrate` é `True`. Antes do upgrade acontecer, faz uma cópia do banco SQLite em `${DATA_DIR}/backups/pre-migrate-YYYYMMDD-HHMMSS.sqlite`. Se a migration falhar, o container sai com código de erro e log claro indicando como restaurar.

A rotação mantém os **10 backups mais recentes** ([§7.5.4](../../prd.md#754-persistência-e-migrations)) — backups mais antigos são removidos automaticamente. Backups manuais via `polaris db backup` ([feature `69_cli_db`](../../state.md)) usam prefixo `manual-` distinto, então a rotação `pre-migrate-*` não os toca.

Esta feature destrava o uso real do container — sem auto-migrate, cada deploy exigiria passo manual de migration. É a última peça do bloco de infra antes do MVP poder receber dados.

---

## Referência nos Specs

- CLAUDE.md: "Notas práticas DDD / Transação / Unit of Work" (entrypoint controla transação) — `run_startup_migrations()` é chamado pelo controller `cli/`, não por service; "Camadas" — gate de auto-migrate é responsabilidade do entrypoint
- prd.md: [§7.5.4 Persistência e migrations](../../prd.md#754-persistência-e-migrations) (fonte principal — define backup pré-migrate, retenção 10, opt-out via `SKIP_AUTO_MIGRATE`), [§7.5.6.6 Manutenção](../../prd.md#7566-manutenção) (CLI `db migrate/rollback/backup/restore` é vizinha mas separada)
- schema.md: — (não toca DB diretamente; consome a infra Alembic da feature 03)
- tools.md: —
- use_cases.md: §1 (auto-migrate no startup com backup pré-migrate), §11 (robustez)

---

## Arquivos Envolvidos

**Criar:**

- `polaris/db/startup.py` — função `run_startup_migrations()` que orquestra: backup → upgrade → cleanup; função privada `_make_pre_migrate_backup(db_path: Path, backups_dir: Path) -> Path` e `_rotate_backups(backups_dir: Path, prefix: str, keep: int) -> list[Path]`
- `tests/integration/db/test_startup_migrations.py` — integration test usando SQLite efêmero + Alembic real

**Modificar:**

- `polaris/cli/main.py` — registrar callback de `app` ou comando `run` que chama `run_startup_migrations()` antes de iniciar o bot/scheduler. **Atenção**: subcomandos administrativos (`users`, `llm`, `db`, `logs`, `stats`) **não** devem disparar auto-migrate — só o comando que efetivamente sobe o serviço (a definir; usar callback do `app` com escopo apropriado, ou comando `run`/`start`). Spec abaixo detalha o gating.

---

## Critérios de Aceitação

**Função `run_startup_migrations`**

- [ ] Assinatura: `def run_startup_migrations() -> None`. Sem argumentos — lê `Settings()` internamente
- [ ] Se `Settings.skip_auto_migrate is True`: emite `logger.info("auto-migrate skipped via SKIP_AUTO_MIGRATE")` e retorna sem fazer nada (sem backup, sem upgrade)
- [ ] Se o arquivo do banco (`Settings.data_dir / "polaris.sqlite"`) **não existe**: pula o backup, executa só o `alembic upgrade head` (primeiro boot — não há nada para fazer backup)
- [ ] Se o banco existe: cria backup em `Settings.data_dir / "backups" / f"pre-migrate-{ts}.sqlite"` onde `ts = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")`; usa `shutil.copy2` (preserva metadados)
- [ ] Cria o diretório `backups/` se não existir
- [ ] Após criar backup, executa `command.upgrade(cfg, "head")` com `cfg = Config("alembic.ini")` e `cfg.set_main_option("sqlalchemy.url", Settings().database_url)`
- [ ] Após upgrade bem-sucedido, executa rotação: mantém os **10** backups com prefix `pre-migrate-` mais recentes (ordenados por mtime); deleta os antigos
- [ ] Backups com prefix `manual-` **não** entram na rotação `pre-migrate-`; a rotação manual em `polaris db backup` fica fora desta feature
- [ ] Logs:
  - `logger.info("pre-migrate backup created: {path}")` ao criar
  - `logger.info("running alembic upgrade head")` antes do upgrade
  - `logger.info("alembic upgrade head completed")` após sucesso
  - `logger.info("rotated backups: kept {kept_count}, deleted {deleted_count}")` após rotação
- [ ] Em caso de falha do `command.upgrade` (qualquer exceção do Alembic): `logger.error("alembic upgrade failed: {exc}; restore via 'polaris db restore {backup_path}' and downgrade the image")`, **re-raise a exceção** (deixa o caller decidir o exit code; quem chama no CLI converte em `sys.exit(1)`)
- [ ] Não silencia erros de I/O do backup — falha de `shutil.copy2` propaga e impede o upgrade (segurança: nunca rodar upgrade sem backup quando o banco existe)

**Integração no CLI**

- [ ] CLI tem um comando `polaris run` (ou equivalente — pode ser o callback default do `app`) que **dispara** `run_startup_migrations()` antes de iniciar o bot/scheduler
- [ ] Subcomandos administrativos **não** disparam auto-migrate. Definir o gating de forma defensiva: explicar em uma linha de docstring por que (`db migrate` deve ser explícito; `users add` etc. precisam ler/escrever em DB já-migrado)
- [ ] Quando `run_startup_migrations()` falha, o comando que a chamou faz `raise typer.Exit(code=1)` — container sai com exit 1 e Docker mostra falha clara
- [ ] Como ainda não existem features de bot/scheduler implementadas (`07_telegram_long_polling`, `45_alerts_scheduler`), o comando `run` desta feature pode ser um **stub** que apenas emite `logger.info("polaris run: bot and scheduler will start here in feature 07/45")` e fica em loop com `signal.pause()` ou `time.sleep` controlado — basta provar que o auto-migrate roda. Features futuras substituem o stub pelo loop real

**Rotação de backups**

- [ ] `_rotate_backups(backups_dir, prefix="pre-migrate-", keep=10)` lista arquivos `{prefix}*.sqlite` em `backups_dir`, ordena por mtime desc, mantém os `keep` mais recentes, deleta o resto
- [ ] Retorna `list[Path]` dos arquivos deletados (útil pro log e teste)
- [ ] Se `< keep` arquivos existem, retorna `[]` (não faz nada)
- [ ] Não toca arquivos cujo nome não começa por `prefix` — `manual-*.sqlite` ficam intactos

**Integration test**

- [ ] `tests/integration/db/test_startup_migrations.py::test_skip_when_env_set` — `Settings.skip_auto_migrate = True` (via monkeypatch); chamar `run_startup_migrations()`; nenhuma alteração no DB e nenhum backup criado
- [ ] `test_first_boot_no_db_runs_upgrade` — banco ainda não existe; chamar `run_startup_migrations()`; após chamada, banco existe e tem todas as 17 tabelas (consultar via `inspector`); diretório `backups/` existe mas está vazio (nada a backupear no first boot)
- [ ] `test_existing_db_creates_backup_then_upgrades` — pré-popular banco em estado pre-migration via `Alembic upgrade base` ou criar arquivo SQLite vazio; chamar `run_startup_migrations()`; verificar que existe arquivo `backups/pre-migrate-YYYYMMDD-HHMMSS.sqlite` e que o banco foi upgradeado
- [ ] `test_backup_rotation_keeps_10` — popular `backups/` com 12 arquivos `pre-migrate-*.sqlite` com mtimes simulados (via `os.utime`); rodar `run_startup_migrations()`; após, `backups/pre-migrate-*.sqlite` tem **10 arquivos** (os 2 mais antigos foram deletados; 1 novo foi criado, totalizando 11 antes da rotação que volta a 10)
- [ ] `test_manual_backups_not_rotated` — popular `backups/` com 5 arquivos `manual-*.sqlite` e 12 `pre-migrate-*.sqlite`; rodar startup; após, todos os 5 `manual-*.sqlite` continuam intactos; `pre-migrate-*.sqlite` foi rotacionado para 10
- [ ] `test_upgrade_failure_propagates` — mockar `command.upgrade` para lançar exceção (via `monkeypatch.setattr` em `alembic.command.upgrade`); chamar `run_startup_migrations()`; assertir que a exceção propaga e que o backup ficou intacto no disco (rede de segurança); log de erro contém o caminho do backup
- [ ] `pytest tests/integration/db/test_startup_migrations.py` passa

**CLI smoke test**

- [ ] `polaris run --help` imprime help sem erro
- [ ] Ao chamar `polaris run` em ambiente com `SKIP_AUTO_MIGRATE=true` e DB já em `head`, o comando emite o log de skip e entra no stub loop (interrompível via SIGINT)
- [ ] `polaris users add 123` (assumindo CLI de feature `15_cli_users` que ainda não existe — feature 06 só precisa garantir que não dispara auto-migrate; exercer essa garantia em integration test seria circular; basta documentação clara no callback)

---

## Fora do Escopo

- Subcomando `polaris db migrate/rollback/backup/restore` — feature [`69_cli_db`](../../state.md). Esta feature 06 cobre só o **auto-migrate no startup** + **backup pré-migrate** dele. O backup manual e o restore manual ficam na CLI.
- Loop real do bot Telegram + APScheduler — features [`07_telegram_long_polling`](../../state.md) e [`45_alerts_scheduler`](../../state.md). O comando `run` aqui é stub.
- Migrations adicionais além da `0001_initial_schema` — cada feature posterior que altere schema entrega sua própria migration; o auto-migrate aqui aplica todas elas em ordem (`alembic upgrade head` resolve a cadeia automaticamente).
- Crypto at-rest dos backups — fora do MVP por [§7.5.8](../../prd.md#758-modelo-de-segurança).
- Restore automático após falha — o spec é explícito que após falha o container sai com código de erro e o usuário restaura manualmente via `polaris db restore <file>` ([§7.5.4](../../prd.md#754-persistência-e-migrations)).
- Migrations a quente (zero-downtime) — fora do MVP; o container desce, sobe na nova versão, migra, sobe.
- Healthcheck Docker que valida estado de migration — fora do MVP.
