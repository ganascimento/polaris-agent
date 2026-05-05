# Feature 69 — cli_db

## Objetivo

Implementar o subcomando administrativo `polaris db` ([§7.5.6.6](../../prd.md#7566-manutenção)) com 4 modos:

- `polaris db migrate` — `alembic upgrade head` (idêntico ao auto-migrate da feature 06, mas **invocável manualmente** sem subir o serviço).
- `polaris db rollback` — `alembic downgrade -1` (desfaz a última migração).
- `polaris db backup` — copia `${DATA_DIR}/polaris.sqlite` para `${DATA_DIR}/backups/manual-<UTC ISO timestamp>.sqlite`.
- `polaris db restore <file>` — restaura o banco a partir do arquivo indicado, com **confirmação interativa** antes de sobrescrever.

A feature **reutiliza a maior parte da plumbing já existente**:

- `polaris/db/startup.py` (feature 06) já tem `_alembic_config(database_url)`, `_make_pre_migrate_backup`, `_rotate_backups` e `run_startup_migrations`. O `migrate` da CLI **chama `run_startup_migrations`** (mesma semântica: backup pré + upgrade + rotação) — não duplicar.
- `rollback` faz backup pré-downgrade no mesmo padrão (segurança ortogonal: rollback também é mutação).
- `backup` reusa `shutil.copy2`.
- `restore` faz backup automático do estado atual antes de sobrescrever (operação destrutiva — preserva o "antes" no backups/).

A feature **não chama LLM**, **não toca DB diretamente** (vai por `alembic` + `shutil`), **não cria migration**, **não muda schema**.

A feature entrega:

1. Novo `polaris/cli/db.py` com `db_app = typer.Typer(...)` e os 4 sub-comandos.
2. Helper `polaris/db/maintenance.py::manual_backup() -> Path` e `restore_from(file: Path) -> Path` (Path do backup automático criado antes do restore). Lógica vive em `polaris/db/` (junto com `startup.py`), não no CLI; CLI só formata.
3. Registro no `polaris/cli/main.py` (`app.add_typer(db_app, name="db")`) sem disparar `run_startup_migrations()` no callback raiz — como os demais admin sub-apps. **`db migrate` dispara explicitamente** dentro do próprio comando (uso voluntário).

Destrava: use case §9 (administração via CLI) e §11 (restore manual de backup via CLI). Resolve operação documentada em [§7.5.4](../../prd.md#754-persistência-e-migrations) ("o usuário pode restaurar com `polaris db restore <backup_file>`") que hoje **não tem implementação** — apenas o backup automático pré-migrate da feature 06 existe.

---

## Referência nos Specs

- CLAUDE.md:
  - "Camadas — controller / service / domain / repository" — CLI = controller; helpers em `polaris/db/maintenance.py`
  - "Convenções de código / Estilo" — output da CLI **hardcoded em inglês**
  - "Convenções de código / Defensive programming" — checagem de fronteira (arquivo backup existe e é válido) é necessária
  - "Convenções de código / Alembic" — `alembic upgrade head` / `alembic downgrade -1` são canônicos
- prd.md:
  - [§7.5.6.6 Manutenção](../../prd.md#7566-manutenção) — comandos canônicos
  - [§7.5.4 Persistência e migrations](../../prd.md#754-persistência-e-migrations) — layout do `/data`, política de backup pré-migrate (10 mais recentes)
- schema.md: — (esta feature não toca schema; opera em cima do banco como um todo)
- tools.md:
  - "tools que **deletam ou alteram irreversivelmente**" lista `db_restore` na seção do protocolo de confirmação ([tools.md §96](../../tools.md)). Tool LLM `db_restore` **fica fora desta feature** (vive em `tools_system` se for promovida — feature 39 cobre o que tem hoje). Operação destrutiva via CLI tem **confirmação interativa via `typer.confirm`**.
- use_cases.md: §9 (`polaris db migrate/rollback/backup/restore`), §11 (restore manual de backup via CLI)

---

## Arquivos Envolvidos

**Criar:**

- `polaris/db/maintenance.py` — funções:
  - `manual_backup() -> Path` — copia `polaris.sqlite` → `backups/manual-<UTC ts>.sqlite`. Retorna o path do backup. Levanta `FileNotFoundError` se não houver banco a copiar.
  - `restore_from(source: Path) -> Path` — valida `source.exists() and source.is_file()`, faz **backup automático** do estado atual em `backups/pre-restore-<UTC ts>.sqlite` (mesmo prefixo de rotação do feature 06? **não — prefixo distinto** `pre-restore-` para diferenciar de `pre-migrate-`), copia `source` → `polaris.sqlite`. Retorna o path do backup pré-restore.
  - `rollback_one() -> Path` — análogo a `run_startup_migrations` mas chama `command.downgrade(cfg, "-1")`. Antes de downgrade: copia banco em `backups/pre-rollback-<UTC ts>.sqlite`. Retorna path do backup. Se DB não existir → `FileNotFoundError` (rollback sem banco não faz sentido).
- `tests/integration/db/test_maintenance.py` — testes de cada helper contra DB efêmero.
- `tests/integration/cli/test_cli_db.py` — invocação dos 4 sub-comandos via `CliRunner`.

**Modificar:**

- `polaris/cli/main.py` — `from polaris.cli.db import db_app; app.add_typer(db_app, name="db")`.
- `polaris/db/startup.py` — extrair `_make_pre_migrate_backup` e `_rotate_backups` para reuso em `polaris/db/maintenance.py` (mover, não duplicar). `startup.py` passa a importar do `maintenance.py`. Comentário em uma linha explica que a função foi promovida para reuso pelo `cli_db`.
- `polaris/cli/db.py` (criar) — `db_app: typer.Typer` com 4 comandos. Lazy-imports do `maintenance.py` dentro das funções (pra não impactar `polaris --version`).

---

## Critérios de Aceitação

**Helpers em `polaris/db/maintenance.py`**

- [ ] `manual_backup() -> Path`:
  - Lê `settings.data_dir`, monta `db_path = data_dir / "polaris.sqlite"`, `backups_dir = data_dir / "backups"`.
  - Se `db_path` não existir: levanta `FileNotFoundError(f"database not found at {db_path}")`. Sem fallback — operador precisa saber.
  - Cria `backups_dir` (com `mkdir(parents=True, exist_ok=True)`).
  - Calcula timestamp UTC: `datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")` — mesmo formato da feature 06.
  - `dest = backups_dir / f"manual-{ts}.sqlite"`.
  - `shutil.copy2(db_path, dest)`.
  - `logger.info("manual backup created: {}", dest)`.
  - Retorna `dest`.
- [ ] `restore_from(source: Path) -> Path`:
  - Valida `source.exists()` e `source.is_file()`; falha → `FileNotFoundError(f"backup file not found: {source}")`.
  - Resolve `db_path = settings.data_dir / "polaris.sqlite"`.
  - Faz backup do estado atual (se existir): `pre_restore = backups_dir / f"pre-restore-{ts}.sqlite"`. Se DB atual não existir (primeiro restore num dir vazio), pula backup e log `WARNING`.
  - `shutil.copy2(source, db_path)` — substitui o banco.
  - `logger.info("database restored from {} (pre-restore backup: {})", source, pre_restore)` — pre_restore pode ser `None` no caso edge.
  - **Não rotaciona** `pre-restore-*` no MVP (rotação só do `pre-migrate-*`; volume é baixo).
  - Retorna `pre_restore` (ou `None`).
- [ ] `rollback_one() -> Path | None`:
  - Lê settings; checa `db_path` existe (caso contrário `FileNotFoundError`).
  - Faz backup `pre-rollback-<ts>.sqlite` no `backups_dir`.
  - Constrói `_alembic_config(database_url)` (reuso do helper já existente em `startup.py` — mover para `maintenance.py` ou re-exportar).
  - Chama `command.downgrade(cfg, "-1")`.
  - Se downgrade falhar: log claro + propaga (operador restaura via `db restore <pre-rollback>`).
  - Retorna o `Path` do backup criado.

**Refactor de `polaris/db/startup.py`**

- [ ] `_make_pre_migrate_backup(db_path, backups_dir, prefix="pre-migrate-")` movido para `maintenance.py` como `_make_backup(db_path, backups_dir, prefix)` — função genérica reutilizada por migrate, rollback e restore.
- [ ] `_rotate_backups(backups_dir, prefix, keep)` movido para `maintenance.py`.
- [ ] `_alembic_config(database_url)` movido para `maintenance.py`.
- [ ] `run_startup_migrations` em `startup.py` continua funcionando (importa do `maintenance.py`); fixtures que mockam `polaris.db.startup` continuam OK (testes do feature 06 não devem quebrar).
- [ ] Public API: `from polaris.db.maintenance import manual_backup, restore_from, rollback_one`.

**Sub-app e registro**

- [ ] `polaris/cli/db.py` define `db_app = typer.Typer(no_args_is_help=True, add_completion=False, help="Database maintenance operations.")`.
- [ ] Registrado em `polaris/cli/main.py` via `app.add_typer(db_app, name="db")`.
- [ ] `polaris db --help` lista `migrate`, `rollback`, `backup`, `restore`.
- [ ] **Nenhum** dos 4 comandos dispara `run_startup_migrations()` **automaticamente** via callback raiz.
- [ ] `polaris db migrate` é o único que chama `run_startup_migrations()` — explicitamente, dentro do próprio comando.
- [ ] Output em **inglês**, hardcoded.

**`polaris db migrate`**

- [ ] Chama `run_startup_migrations()` (reusa feature 06: backup pré-migrate + upgrade head + rotação).
- [ ] Sucesso: imprime `database migrated to head`. Exit 0.
- [ ] Falha: propaga `Exception`; CLI captura no boundary e imprime `migration failed: <exc>` em stderr; exit 1.
- [ ] Diferente do auto-migrate (feature 06 — opt-out via `SKIP_AUTO_MIGRATE`): **nunca** respeita `SKIP_AUTO_MIGRATE` aqui. Operador chamou explicitamente.
- [ ] **Sem confirmação interativa** — `migrate` é forward, não destrutivo (backup pré-migrate cobre).

**`polaris db rollback`**

- [ ] **Pede confirmação interativa** via `typer.confirm("downgrade by one revision (last migration will be reverted)?", default=False)`. Default `False` → `<enter>` cancela.
- [ ] Aceita opção `--yes / -y` para pular confirmação (pra automação / scripts). Default `False`.
- [ ] Se confirmado: chama `rollback_one()`; imprime `rolled back one revision (pre-rollback backup: <path>)`. Exit 0.
- [ ] Se não confirmado: imprime `aborted`; exit 0 (não erro — usuário desistiu).
- [ ] Falha do downgrade: propaga; mensagem em stderr `rollback failed: <exc>; restore via 'polaris db restore <pre-rollback path>'`; exit 1.

**`polaris db backup`**

- [ ] Chama `manual_backup()`; imprime `backup created: <path>`. Exit 0.
- [ ] Sem confirmação (operação aditiva, não destrutiva).
- [ ] Sem flags adicionais (sem `--dest`); destino é fixo no layout do PRD §7.5.4.
- [ ] Banco ausente: `FileNotFoundError` propagado; CLI imprime stderr `database not found: <path>`; exit 1.

**`polaris db restore <file>`**

- [ ] Argumento posicional `file: Path` obrigatório (`typer.Argument(..., exists=False)` — checagem feita em `restore_from`).
- [ ] Resolve `file` para path absoluto antes de chamar helper.
- [ ] **Pede confirmação interativa**: `typer.confirm(f"this will REPLACE the current database with {file}. continue?", default=False)`. Default `False`.
- [ ] Aceita `--yes / -y` para pular confirmação.
- [ ] Se confirmado: chama `restore_from(file)`; imprime `database restored from <file> (pre-restore backup: <path>)` (ou `(no pre-restore backup: previous DB missing)` no edge case). Exit 0.
- [ ] Se não confirmado: imprime `aborted`; exit 0.
- [ ] Arquivo de origem não existe: `FileNotFoundError` propagado; CLI imprime stderr `backup file not found: <file>`; exit 1.

**Tests — integration (helpers)**

- [ ] Fixture `_data_dir(tmp_path, monkeypatch)` que setta `DATA_DIR=tmp_path`, envs falsos e roda `alembic upgrade head` em `tmp_path/polaris.sqlite`. Reset de `get_settings.cache_clear()` antes/depois.
- [ ] `test_manual_backup_creates_file_with_manual_prefix`:
  - Após fixture, `path = manual_backup()`; `path.exists()`; `path.parent.name == "backups"`; `path.name.startswith("manual-")`; `path.suffix == ".sqlite"`.
- [ ] `test_manual_backup_raises_when_db_missing`:
  - Não roda `alembic upgrade` (skip fixture); `manual_backup()` levanta `FileNotFoundError`.
- [ ] `test_manual_backup_creates_backups_dir_if_missing`:
  - Apaga `tmp_path/backups` se existir; `manual_backup()`; `(tmp_path/"backups").is_dir()`.
- [ ] `test_restore_from_replaces_db_and_creates_pre_restore`:
  - Faz `manual_backup()` → tem `backup1`; modifica banco (criar `LLMUsageModel` row, commit); chama `restore_from(backup1)`; verifica que: (a) o banco foi substituído (linha não existe mais via SELECT), (b) `pre-restore-*.sqlite` existe.
- [ ] `test_restore_from_raises_when_source_missing`:
  - `restore_from(tmp_path / "missing.sqlite")` → `FileNotFoundError`.
- [ ] `test_restore_from_handles_missing_current_db`:
  - Apaga `polaris.sqlite`; `restore_from(backup1)` deve copiar source → `polaris.sqlite`; pre-restore retornado é `None`.
- [ ] `test_rollback_one_creates_pre_rollback_and_downgrades`:
  - DB em head; `rollback_one()` retorna path `pre-rollback-*`. DB ficou na revisão anterior (verificar via `MigrationContext.get_current_revision()`).
- [ ] `test_rollback_one_raises_when_db_missing`:
  - Banco ausente; `rollback_one()` → `FileNotFoundError`.

**Tests — CLI**

- [ ] Fixture `_cli_db_env(tmp_path, monkeypatch)` similar à do feature 67/68 + `alembic upgrade head` no DB efêmero.
- [ ] Cada teste reseta `get_settings.cache_clear()`.
- [ ] `test_db_migrate_idempotent_when_at_head`:
  - DB já em head; `runner.invoke(app, ["db","migrate"])`; exit 0; output contém `database migrated to head`. Verificar que `pre-migrate-*` foi criado em `backups/`.
- [ ] `test_db_migrate_propagates_failure`:
  - `monkeypatch.setattr("polaris.cli.db.run_startup_migrations", lambda: (_ for _ in ()).throw(RuntimeError("oops")))`; invoke; exit 1; stderr `migration failed: oops`.
- [ ] `test_db_backup_writes_manual_file`:
  - `runner.invoke(app, ["db","backup"])`; exit 0; output contém `backup created:` e o path; conferir que arquivo existe.
- [ ] `test_db_backup_db_missing`:
  - Apagar `polaris.sqlite`; invoke; exit 1; stderr `database not found:`.
- [ ] `test_db_rollback_aborts_without_confirmation`:
  - `runner.invoke(app, ["db","rollback"], input="\n")` (enter sem y); exit 0; output `aborted`.
- [ ] `test_db_rollback_with_yes_skips_confirmation`:
  - `runner.invoke(app, ["db","rollback","--yes"])`; exit 0; output contém `rolled back`. Verificar que `pre-rollback-*.sqlite` existe e que `MigrationContext.get_current_revision()` aponta para revisão anterior.
- [ ] `test_db_rollback_y_short_alias`: `runner.invoke(app,["db","rollback","-y"])` mesma semântica.
- [ ] `test_db_rollback_propagates_failure`:
  - Mockar `polaris.cli.db.rollback_one` para `RuntimeError`; `--yes`; exit 1; stderr `rollback failed:` + sugestão de restore.
- [ ] `test_db_restore_aborts_without_confirmation`:
  - `manual_backup()` → `backup1`; `runner.invoke(app, ["db","restore", str(backup1)], input="\n")`; exit 0; output `aborted`.
- [ ] `test_db_restore_with_yes_replaces_db`:
  - Mesmo setup; `runner.invoke(app,["db","restore", str(backup1), "--yes"])`; exit 0; output contém `database restored`. Verificar que `pre-restore-*.sqlite` existe.
- [ ] `test_db_restore_missing_file_exits_1`:
  - `runner.invoke(app,["db","restore","/tmp/does-not-exist.sqlite","--yes"])`; exit 1; stderr `backup file not found`.
- [ ] `test_db_subcommand_does_not_run_migrations_via_callback`:
  - Spy em `polaris.db.startup.run_startup_migrations` no callback raiz; invocar `db backup`; spy `call_count == 0` (apenas `db migrate` chama, e direto via `polaris.cli.db.run_startup_migrations` — verificar separadamente).

**Convenções**

- [ ] `pytest tests/integration/db tests/integration/cli` passa.
- [ ] `pytest` (suíte completa) passa, **incluindo testes existentes da feature 06** (`tests/integration/db/test_startup_migration.py` etc.) — refactor não quebra.
- [ ] `ruff check polaris tests` passa.
- [ ] Sem chamada de LLM, sem rede.
- [ ] CLI **não** dispara `run_startup_migrations()` via callback raiz.
- [ ] `db migrate` reutiliza `run_startup_migrations` da feature 06 — não duplica lógica de backup/upgrade/rotação.
- [ ] Confirmações interativas usam `typer.confirm(default=False)` — operador precisa digitar `y` explicitamente. `--yes / -y` para automação.
- [ ] Output da CLI hardcoded em inglês.
- [ ] Helpers de `maintenance.py` usam `loguru` para logs (nunca `print()`).
- [ ] `shutil.copy2` (preserva metadata) — não `shutil.copy`.

---

## Fora do Escopo

- **Validação semântica do arquivo de restore** (verificar que é um SQLite válido antes de copiar) — fora; `shutil.copy2` é byte-copy. Se restore corromper, operador volta para o `pre-restore-*` e investiga.
- **Restore parcial** (só certas tabelas) — fora; restore é byte-replace do banco inteiro.
- **`db migrate <revision>`** (upgrade pra revisão específica, não-head) — fora; PRD lista só `migrate` (head) e `rollback` (-1). Casos avançados via `alembic` direto no container.
- **`db rollback --steps N`** (downgrade > 1) — fora; PRD lista `-1`. Múltiplos rollbacks = chamar `rollback` N vezes.
- **`db status`** (revisão atual) — fora; cobertura indireta via `polaris config show` (feature 16) e `alembic current` direto.
- **Listagem de backups** (`db backups list/clean`) — fora; operador inspeciona via `ls /data/backups/` ou `polaris logs view`.
- **Tool LLM `db_restore`** — fora; mencionada no protocolo de confirmação de tools.md mas não está em `tools_system` (feature 39). Restore via chat seria perigoso demais — CLI é o caminho oficial.
- **Encrypted backup** (cripto-em-rest do dump SQLite) — fora; PRD §7.5.8 lista cripto-at-rest como pós-MVP.
- **Backup remoto / S3** — fora; backup é local em `${DATA_DIR}/backups/`. Operador sincroniza pra remoto via cron externo, fora do escopo da imagem.
- **`db backup --keep N`** — fora; `manual-*` não rotaciona (volume baixo, operador limpa manualmente).
- **Rotação automática de `pre-restore-*`** — fora; baixa frequência. Adicionar quando aparecer demanda real.
- **Compactação dos backups** (`.sqlite.gz`) — fora; SQLite já é binário compacto.
