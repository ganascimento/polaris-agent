# Feature 15 — cli_users

## Objetivo

Implementar os comandos `polaris users add/remove/list` ([§7.5.6.1](../../prd.md#7561-gestão-de-usuários-autorizados)) e materializar a **persistência da lista de usuários autorizados** com a regra de precedência **DB > env** ([§7.5.6.7](../../prd.md#7567-persistência-e-precedência-de-configuração)). Com esta feature, o usuário deixa de depender de `AUTHORIZED_TELEGRAM_IDS` no `.env` para autorizar / revogar devices em runtime — a CLI escreve em DB e o gateway da feature [`08_auth_gateway_bootstrap`](../08_auth_gateway_bootstrap/spec.md) passa a consultar o DB primeiro.

A feature entrega:

1. **Nova tabela `authorized_user`** em `polaris/db/models/` (1 entidade = 1 arquivo) + migração Alembic.
2. **Slice DDD `polaris/users/`** (CRUD simples conforme [CLAUDE.md "DDD incremental"](../../../CLAUDE.md)) com `domain/authorized_user.py` (dataclass), `repository.py`, `mapper.py`, `service.py`.
3. **Subcomandos `polaris users {list,add,remove}`** em `polaris/cli/users.py` registrados como `app.add_typer(...)` no `polaris/cli/main.py`.
4. **Modificação no gateway** (`polaris/bot/gateway.py::authorize_or_log`) para consultar `AuthorizedUserService.list_ids()` antes de cair na lista do `Settings.authorized_telegram_ids`.
5. **Bootstrap mode preservado** — quando DB **e** env estão vazios, modo bootstrap permanece (loga ID + bloqueia).

A precedência canônica fica: **DB com pelo menos 1 row → usa só DB; DB vazio + env preenchido → usa env (sem persistir auto); DB vazio + env vazio → bootstrap mode**. Promove `polaris users add <id>` em runtime ao caminho oficial.

Destrava: feature [`17_setup_readme`](../17_setup_readme/spec.md) (README pode instruir o caminho `polaris users add` em runtime); operação de "adicionar 2º device autorizado via CLI" listada em use cases §1.

---

## Referência nos Specs

- CLAUDE.md:
  - "Camadas — controller / service / domain / repository" — CLI subcomando é controller, abre sessão e chama `AuthorizedUserService`
  - "DDD incremental" — slice CRUD simples (entidade magra, mapper + repo + service preservando "Model não vaza")
  - "Notas práticas DDD / Transação / Unit of Work" — subcomando CLI abre `get_session()`, comita ou rolls back
  - "Convenções de código" — código em inglês; mensagens de output da CLI **hardcoded em inglês** ([§5.6.4](../../prd.md#564-localização-i18n) — output da CLI não é traduzido)
- prd.md: [§7.5.6.1 Gestão de usuários autorizados](../../prd.md#7561-gestão-de-usuários-autorizados) (comandos canônicos), [§7.5.6.7 Persistência e precedência](../../prd.md#7567-persistência-e-precedência-de-configuração), [§7.5.3 Controle de acesso em runtime](../../prd.md#753-controle-de-acesso-em-runtime) (gateway + bootstrap)
- schema.md: [`authorized_user`](../../schema.md#authorized_user) — nova tabela criada nesta feature (modelo no `polaris/db/models/authorized_user.py` + migração)
- tools.md: —
- use_cases.md: §1 (adicionar 2º device autorizado via CLI), §9 (`polaris users add/remove/list`)

---

## Arquivos Envolvidos

**Criar:**

- `polaris/db/models/authorized_user.py` — `AuthorizedUserModel` com colunas `id: int PK auto`, `telegram_user_id: int UNIQUE NOT NULL`, `label: str | None`, `created_at: datetime NOT NULL`. Sem relationships (entidade isolada)
- `migrations/versions/0002_authorized_user.py` — migração Alembic alongside (`op.create_table(...)` + downgrade `op.drop_table`); incluir UNIQUE constraint em `telegram_user_id`
- `polaris/users/__init__.py` — re-export do slice
- `polaris/users/domain/__init__.py`
- `polaris/users/domain/authorized_user.py` — `@dataclass class AuthorizedUser` com `id: int | None`, `telegram_user_id: int`, `label: str | None`, `created_at: datetime`. `__post_init__` valida `telegram_user_id > 0`
- `polaris/users/mapper.py` — `AuthorizedUserMapper(Mapper[AuthorizedUserModel, AuthorizedUser])`
- `polaris/users/repository.py` — `AuthorizedUserRepository(session)` com `.list_all() -> list[AuthorizedUser]`, `.list_ids() -> list[int]`, `.find_by_telegram_id(tid) -> AuthorizedUser | None`, `.add(tid, label=None) -> AuthorizedUser`, `.remove(tid) -> bool` (retorna `True` se removeu, `False` se não existia)
- `polaris/users/service.py` — `AuthorizedUserService(session)` com mesmos métodos, delegando ao repository
- `polaris/cli/users.py` — `users_app = typer.Typer(...)` com 3 comandos: `list`, `add`, `remove`
- `tests/unit/users/__init__.py`
- `tests/unit/users/test_authorized_user_domain.py` — invariantes da dataclass
- `tests/integration/users/__init__.py`
- `tests/integration/users/test_authorized_user_repository.py` — repository CRUD
- `tests/integration/users/test_authorized_user_service.py` — service (paridade fina com repo)
- `tests/integration/cli/__init__.py` (se ainda não existir)
- `tests/integration/cli/test_cli_users.py` — invocação dos subcomandos via `CliRunner` do Typer
- `tests/integration/db/test_alembic_drift_authorized_user.py` (ou estender `test_alembic_drift.py`) — cobre migração 0002 sem drift
- `tests/integration/bot/test_gateway_db_precedence.py` — gateway usa DB quando há rows; cai em env quando DB vazio

**Modificar:**

- `.specs/schema.md` — adicionar a seção `authorized_user` e a linha no índice de tabelas, mantendo-a como fonte canônica do schema
- `polaris/db/models/__init__.py` — re-export `AuthorizedUserModel`
- `polaris/bot/gateway.py::authorize_or_log` — consultar `AuthorizedUserService` (via `get_session()` curto) antes de cair em `Settings.authorized_telegram_ids`
- `polaris/cli/main.py` — `from polaris.cli.users import users_app; app.add_typer(users_app, name="users")`. Documentar em uma linha que o comando **não** dispara `run_startup_migrations()` (subcomando administrativo)
- `polaris/users/__init__.py` — re-export `AuthorizedUser`, `AuthorizedUserService`, `AuthorizedUserRepository`

---

## Critérios de Aceitação

**Tabela e migração**

- [ ] `polaris/db/models/authorized_user.py::AuthorizedUserModel`:
  - `__tablename__ = "authorized_user"`
  - `id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)`
  - `telegram_user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)` com `UniqueConstraint` sobre essa coluna
  - `label: Mapped[str | None] = mapped_column(String, nullable=True)`
  - `created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.current_timestamp())`
- [ ] Migração `0002_authorized_user.py` em `migrations/versions/`:
  - `revision = "0002"` , `down_revision = "0001"`
  - `upgrade()` cria a tabela via `op.create_table(...)`
  - `downgrade()` faz `op.drop_table("authorized_user")`
  - `compare_metadata` (drift test) confirma sincronia após upgrade
- [ ] `Base.metadata.tables` contém `authorized_user` após esta feature
- [ ] `polaris/db/models/__init__.py` re-exporta `AuthorizedUserModel`

**Domain**

- [ ] `AuthorizedUser` é `@dataclass` com `id: int | None` (None ao criar antes de flush), `telegram_user_id: int`, `label: str | None`, `created_at: datetime`
- [ ] `__post_init__` levanta `ValueError("telegram_user_id must be positive")` quando `<= 0`
- [ ] Domain puro (sem `polaris.db.*` exceto enums irrelevantes; sem sqlalchemy)

**Repository**

- [ ] `AuthorizedUserRepository(session)` recebe `Session` no construtor; **não** comita
- [ ] `.list_all() -> list[AuthorizedUser]` — `select(AuthorizedUserModel).order_by(created_at)`; converte cada row via `AuthorizedUserMapper.to_entity`. **Nunca** retorna `Model`
- [ ] `.list_ids() -> list[int]` — query otimizada `select(AuthorizedUserModel.telegram_user_id).order_by(...)`; `[row[0] for row in result]` — **não** carrega entidade completa (caminho hot do gateway)
- [ ] `.find_by_telegram_id(tid: int) -> AuthorizedUser | None` — `where(telegram_user_id == tid)`; converte
- [ ] `.add(telegram_user_id: int, label: str | None = None) -> AuthorizedUser` — usa `polaris.db.upsert.upsert_returning(session, AuthorizedUserModel, conflict_columns=["telegram_user_id"], values={"telegram_user_id": tid, "label": label}, update_columns=["label"])` (idempotente — re-add atualiza label sem duplicar). Converte e retorna
- [ ] `.remove(telegram_user_id: int) -> bool` — `delete(AuthorizedUserModel).where(telegram_user_id == tid)`; retorna `result.rowcount > 0`. **Não** levanta se não encontrar; retorna `False`
- [ ] Repository **não** filtra por `id` PK em interface pública — telegram_user_id é a chave funcional

**Service**

- [ ] `AuthorizedUserService(session)` instancia repo internamente
- [ ] Métodos delegam: `.list_all()`, `.list_ids()`, `.find_by_telegram_id(tid)`, `.add(tid, label)`, `.remove(tid)`
- [ ] Service **não** importa `AuthorizedUserModel`. Verificável por grep
- [ ] Service **não** comita

**CLI subcomandos** (`polaris users ...`)

- [ ] `polaris users list` — abre `get_session()`; chama `AuthorizedUserService.list_all()`; imprime tabela formatada com `telegram_user_id`, `label`, `created_at` (formato ISO). Sem rows: imprime `"no authorized users in DB"` e exit 0. **Não** comita (read-only)
- [ ] `polaris users add <telegram_user_id> [--label <text>]` — `telegram_user_id: int` argumento posicional obrigatório; `--label` opcional; chama `service.add(...)`; comita; imprime `"authorized telegram_user_id={tid}"` (com label entre parênteses se fornecido); exit 0. Em caso de erro, imprime stderr e exit 1
- [ ] `polaris users remove <telegram_user_id>` — argumento `int`; chama `service.remove(...)`; comita; se True imprime `"removed telegram_user_id={tid}"`; se False imprime `"telegram_user_id={tid} was not authorized"` e exit 0 (idempotente; não erro)
- [ ] **Nenhum** subcomando dispara `run_startup_migrations()` — subcomandos administrativos não devem auto-migrate (gating já estabelecido pela feature 06; documentar em uma linha de comentário no callback do `app` ou na função do subcomando)
- [ ] Output em **inglês**, hardcoded — output da CLI não é traduzido por [§5.6.4](../../prd.md#564-localização-i18n)
- [ ] Erros propagam com `typer.Exit(code=1)` e mensagem em stderr

**Modificação do gateway**

- [ ] `polaris/bot/gateway.py::authorize_or_log` agora consulta DB antes do env:
  ```python
  def authorize_or_log(update: Update) -> bool:
      user = update.effective_user
      if user is None:
          return False
      authorized_ids = _resolve_authorized_ids()
      # restante da lógica permanece (bootstrap, autorizado, unauthorized)
  ```
- [ ] `_resolve_authorized_ids()`:
  - Abre `get_session()` próprio
  - Consulta `AuthorizedUserService(session).list_ids()`
  - Se lista **não-vazia**: retorna lista (DB tem precedência)
  - Se lista **vazia**: cai em `Settings.authorized_telegram_ids` (env)
  - Se ambos vazios: retorna `[]` (bootstrap mode preservado)
- [ ] Falha de DB no resolve (DB indisponível): emitir `logger.error("authorized users resolve failed: {}", exc)` e cair em env (best-effort; não derruba o gateway)
- [ ] Comportamento do bootstrap mode permanece: lista efetiva vazia → log `[BOOTSTRAP]` (mensagem da feature 08 inalterada)
- [ ] Performance do hot path: `_resolve_authorized_ids` é chamado a cada mensagem do bot. SELECT em tabela tiny (≤ 5 rows típico) sem cache é tolerável; se virar gargalo no futuro, cachear in-memory com TTL curto

**Tests — domain**

- [ ] `test_authorized_user_valid_construction`
- [ ] `test_authorized_user_telegram_id_must_be_positive` — `0` e `-1` levantam `ValueError`
- [ ] `test_authorized_user_label_optional` — `label=None` OK
- [ ] `test_authorized_user_id_optional` — `id=None` OK (entidade pré-flush)

**Tests — repository (integration)**

- [ ] `test_list_all_empty` — DB recém-migrado → `repo.list_all() == []`
- [ ] `test_add_creates_row` — `repo.add(123, label="phone")`; `session.flush()`; `repo.list_all()` retorna 1 entidade com `telegram_user_id=123, label="phone"`
- [ ] `test_add_idempotent` — `repo.add(123)`; `repo.add(123, label="updated")`; `session.flush()`; count = 1; `find_by_telegram_id(123).label == "updated"`
- [ ] `test_remove_existing_returns_true` — add then remove; `True` retornado; count = 0
- [ ] `test_remove_nonexistent_returns_false` — `repo.remove(999)` em DB vazio → `False`; sem erro
- [ ] `test_list_ids_returns_telegram_ids_only` — add 3 rows; `repo.list_ids() == [tid1, tid2, tid3]` (ordenado por `created_at`)
- [ ] `test_find_by_telegram_id_existing` — após add, retorna entidade
- [ ] `test_find_by_telegram_id_missing_returns_none` — DB vazio → `None`
- [ ] `test_repository_does_not_commit` — spy em `session.commit`; chamadas a add/remove; spy `call_count == 0`
- [ ] `test_repository_returns_entity_not_model` — verificar `isinstance(...)`
- [ ] `test_unique_constraint_on_telegram_user_id` — sem upsert (insert direto via `session.execute`), 2 inserts com mesmo tid levantam `IntegrityError` (proteção do banco)

**Tests — service**

- [ ] Paridade fina com repository — service só delega; teste cobre que cada método chama o repo correspondente (via spy) e retorna o resultado.
- [ ] `test_service_does_not_import_model` — grep no arquivo service.py.

**Tests — CLI**

- [ ] `tests/integration/cli/test_cli_users.py` usa `typer.testing.CliRunner` para invocar `app`. Fixture redirecionando `Settings.data_dir` para `tmp_path` + auto-migrate uma vez ou usando fixture `integration_db` similar; precisa que `get_session` aponte para esse DB.
- [ ] `test_users_list_empty` — `runner.invoke(app, ["users", "list"])`; `result.exit_code == 0`; `"no authorized users"` em `result.output`
- [ ] `test_users_add_persists` — `runner.invoke(app, ["users", "add", "12345", "--label", "phone"])`; exit 0; output `"authorized telegram_user_id=12345"` e `"phone"`; após chamada, query no DB confirma row
- [ ] `test_users_add_then_list_shows_user` — sequência `add` + `list`; output do list contém `12345` e `phone`
- [ ] `test_users_remove_existing` — pré-add via service direto; `runner.invoke(app, ["users", "remove", "12345"])`; exit 0; output `"removed"`; DB vazio depois
- [ ] `test_users_remove_nonexistent_idempotent` — `remove 999` sem add prévio; exit 0; output `"was not authorized"` (sem erro)
- [ ] `test_users_add_invalid_id_arg` — `add abc` (não-int); Typer rejeita com exit code != 0; mensagem em stderr (`Invalid value` do Typer)
- [ ] `test_users_subcommand_does_not_run_migrations` — patchar `polaris.db.startup.run_startup_migrations` como spy; invocar `users list`; spy `call_count == 0` (verifica gating)

**Tests — gateway DB precedence**

- [ ] `test_gateway_uses_db_when_present` — pré-add user 100 via service; `Update` com user 100; `setenv("AUTHORIZED_TELEGRAM_IDS", "")`; `authorize_or_log(update) is True` (DB win); env vazio não bloqueia
- [ ] `test_gateway_env_only_when_db_empty` — DB vazio; `setenv("AUTHORIZED_TELEGRAM_IDS", "200")`; user 200 → True (env path); user 999 → False
- [ ] `test_gateway_bootstrap_when_both_empty` — DB vazio + env vazio; user 555 → False + log `[BOOTSTRAP]`
- [ ] `test_gateway_db_precedence_outsider` — pré-add user 100; `setenv("AUTHORIZED_TELEGRAM_IDS", "100,200")`; user 200 (no env mas não em DB) → False (DB ignora env quando preenchido)
- [ ] `test_gateway_handles_db_failure_gracefully` — patchar `AuthorizedUserService.list_ids` para `side_effect=OperationalError`; `setenv("AUTHORIZED_TELEGRAM_IDS","100")`; user 100 → True (fallback ao env); log ERROR captura `"authorized users resolve failed"`

**Convenções**

- [ ] `pytest tests/unit/users tests/integration/users tests/integration/cli tests/integration/bot` passa
- [ ] `ruff check polaris tests` passa
- [ ] Migração 0002 testada via drift check; `alembic upgrade head` em DB já em `0001` aplica `0002` sem erro; `alembic downgrade -1` reverte limpo
- [ ] Domínio `polaris/users/domain/authorized_user.py` não importa sqlalchemy (verificável por grep / unit test isolado)

---

## Fora do Escopo

- **CLI `polaris config show`** — feature [`16_cli_llm_config`](../16_cli_llm_config/spec.md). `config show` agrega view geral; `users` é só usuário.
- **CLI `polaris users grant-temp <id> --until <date>`** — fora; modelo é binário (autorizado/não), sem janela temporal.
- **CLI `polaris users export` / backup** — fora.
- **Auditoria de tentativas de outsider** (tabela `auth_attempts`) — fora; log é o registro oficial.
- **Auto-bootstrap em primeira execução** (popular DB do `.env` automaticamente no startup) — explicitamente fora. PRD prescreve precedência DB > env, sem migração automática.
- **Validação semântica de `label`** (max length, charset) — fora; campo é livre.
- **Soft delete** (manter histórico) — fora; remove é hard delete (linha some). Auditoria mora em log.
- **Sincronização com lista de admins do bot via Telegram API** — fora.
- **Cache em memória dos `list_ids` no gateway** — fora; tabela tiny + DB local SQLite + single-user = consulta direta é trade-off aceito. Otimizar quando observável (`polaris stats` ou logs).
- **Comandos `users disable/enable`** — fora; remove + add cobre o caso.
