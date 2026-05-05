# Feature 68 — cli_logs

## Objetivo

Implementar o subcomando administrativo `polaris logs` ([§7.5.6.4](../../prd.md#7564-logs)) com três modos:

- `polaris logs view` — abre `lnav` no log atual (TUI interativo); foreground.
- `polaris logs tail` — equivalente a `tail -f` (sem TUI; útil em script / fora do TTY).
- `polaris logs path` — imprime o caminho absoluto do log atual.

A feature **não persiste nada** (não toca DB), **não chama LLM**, **não muda schema**. Toda ação é wiring de subprocess sobre o arquivo `${DATA_DIR}/logs/polaris.log` que a feature 05 (logging_redaction) já produz e a feature 02 (Dockerfile) já provê com `lnav` instalado no container.

A feature entrega:

1. Novo `polaris/cli/logs.py` com `logs_app = typer.Typer(...)` e os 3 sub-comandos.
2. Helper interno `polaris/observability/log_path.py::current_log_path() -> Path` (function pura — `get_settings().data_dir / "logs" / "polaris.log"`) reutilizável em testes e em outras features que precisem do caminho.
3. Registro no `polaris/cli/main.py` (`app.add_typer(logs_app, name="logs")`) sem disparar `run_startup_migrations()` — admin path padrão.

Os comandos `view` e `tail` usam `os.execvp` (substituem o processo) para que **o TTY original receba o controle direto** — `lnav` precisa de TTY interativo, e `tail -f` precisa que `Ctrl+C` mate o tail e não retorne ao prompt do typer. Evita pipe + buffer + fila do Python que quebraria a TUI do `lnav`.

Destrava: use case §9 (administração via CLI) e §11 (robustez — operador inspeciona `polaris.log` quando algo dá errado, sem precisar entrar manualmente no container e digitar o path).

---

## Referência nos Specs

- CLAUDE.md:
  - "Camadas — controller / service / domain / repository" — CLI = controller; aqui é controller mais magro do projeto (sem service, sem DB).
  - "Convenções de código / Estilo" — output da CLI **hardcoded em inglês**.
  - "Convenções de código / Logging" — `loguru` é o único caminho; este feature não escreve log próprio (não há lógica de negócio).
  - "Convenções de código / Defensive programming" — checagem de fronteira (arquivo existe, `lnav` instalado) é necessária aqui porque o ambiente é externo.
- prd.md:
  - [§7.5.6.4 Logs](../../prd.md#7564-logs) — comandos canônicos + cheat sheet de `lnav`
  - [§7.5.4 Persistência e migrations](../../prd.md#754-persistência-e-migrations) — layout do `/data` define o path canônico do log
- schema.md: —
- tools.md: — (não há tool LLM equivalente — operador-only)
- use_cases.md: §9 (`polaris logs view/tail/path`)

---

## Arquivos Envolvidos

**Criar:**

- `polaris/cli/logs.py` — `logs_app: typer.Typer` com `view`, `tail`, `path`.
- `polaris/observability/log_path.py` — helper `current_log_path() -> Path`.
- `tests/unit/observability/test_log_path.py` — testa `current_log_path` com `DATA_DIR` mockado.
- `tests/integration/cli/test_cli_logs.py` — invocação dos 3 sub-comandos via `CliRunner`.

**Modificar:**

- `polaris/observability/__init__.py` — re-export `current_log_path`.
- `polaris/cli/main.py` — `from polaris.cli.logs import logs_app; app.add_typer(logs_app, name="logs")`.
- `polaris/observability/logging.py` — refatorar `configure_logging()` para usar `current_log_path()` em vez de calcular `settings.data_dir / "logs" / "polaris.log"` inline (única fonte de verdade).

---

## Critérios de Aceitação

**Helper de caminho**

- [ ] `polaris/observability/log_path.py::current_log_path() -> Path` retorna `get_settings().data_dir / "logs" / "polaris.log"`.
- [ ] **Não** cria diretórios; é apenas builder de path. Side-effect de `mkdir` permanece em `configure_logging()`.
- [ ] Re-exportado em `polaris/observability/__init__.py`.
- [ ] `polaris/observability/logging.py::configure_logging` consome `current_log_path()` (refactor interno; não muda semântica).

**Sub-app e registro**

- [ ] `polaris/cli/logs.py` define `logs_app = typer.Typer(no_args_is_help=True, add_completion=False, help="Inspect Polaris logs.")`.
- [ ] Registrado em `polaris/cli/main.py` via `app.add_typer(logs_app, name="logs")`.
- [ ] `polaris logs --help` lista `view`, `tail`, `path`.
- [ ] **Nenhum** dos 3 comandos dispara `run_startup_migrations()` — verificável via spy patch.
- [ ] Output em **inglês**, hardcoded.

**`polaris logs path`**

- [ ] Imprime o path absoluto via `typer.echo(str(current_log_path()))`. Exit 0.
- [ ] **Funciona mesmo se o arquivo não existir** — é só um echo do path. Não confundir com `view`/`tail`.
- [ ] Sem flags, sem argumentos, sem leitura de DB.

**`polaris logs view`**

- [ ] Resolve o path via `current_log_path()`.
- [ ] Se path **não existe**: imprime em stderr `log file not found: <path>` e `typer.Exit(code=1)`. Não tenta executar `lnav`.
- [ ] Se `lnav` não está em `$PATH` (`shutil.which("lnav") is None`): imprime em stderr `lnav not found on PATH; install lnav or use 'polaris logs tail'` e `typer.Exit(code=1)`.
- [ ] Caso contrário: chama `os.execvp("lnav", ["lnav", str(path)])`. Substitui o processo — `polaris logs view` **não** retorna em caso de sucesso (lnav assume o TTY).
- [ ] **Sem captura de stdout/stderr** — `lnav` precisa do TTY direto.

**`polaris logs tail`**

- [ ] Resolve o path via `current_log_path()`.
- [ ] Se path **não existe**: imprime em stderr `log file not found: <path>` e `typer.Exit(code=1)`. Não tenta executar `tail`.
- [ ] Caso contrário: `os.execvp("tail", ["tail", "-F", str(path)])`. **`-F`** (não `-f`) — segue rotação do loguru (arquivo recriado à meia-noite).
- [ ] Sem flags adicionais (`-n`, `--lines`) no MVP. Operador que precisar usa `lnav` direto.
- [ ] **`tail` é assumido instalado** (Linux/macOS); não verifica via `shutil.which` — diferente de `lnav` (lnav é dep extra do Dockerfile).

**Tests — unit**

- [ ] `tests/unit/observability/test_log_path.py::test_current_log_path_uses_data_dir`:
  - `monkeypatch.setenv("DATA_DIR", "/tmp/test-polaris")`; `monkeypatch.setenv("TELEGRAM_BOT_TOKEN","x")`; `monkeypatch.setenv("LLM_API_KEY","x")`; `get_settings.cache_clear()`.
  - `assert current_log_path() == Path("/tmp/test-polaris/logs/polaris.log")`.
- [ ] `test_current_log_path_does_not_create_dir`: `tmp_path` vazio; chamar `current_log_path()`; `(tmp_path/"logs").exists() is False`.

**Tests — CLI**

- [ ] Fixture `_cli_env(tmp_path, monkeypatch)`:
  - `monkeypatch.setenv("DATA_DIR", str(tmp_path))`; `monkeypatch.setenv("TELEGRAM_BOT_TOKEN","x")`; `monkeypatch.setenv("LLM_API_KEY","x")`.
  - `get_settings.cache_clear()` no início e no final.
- [ ] `test_logs_path_prints_data_dir_log_path`:
  - `runner.invoke(app, ["logs", "path"])`; exit 0; `result.output.strip() == str(tmp_path / "logs" / "polaris.log")`.
- [ ] `test_logs_path_works_when_log_missing`:
  - Não cria o arquivo; ainda assim exit 0 e path correto (path comando é puro echo).
- [ ] `test_logs_view_missing_file_exits_1`:
  - Log file não existe; `runner.invoke(app, ["logs", "view"])`; exit 1; stderr contém `log file not found`.
- [ ] `test_logs_view_lnav_missing_exits_1`:
  - Criar `tmp_path / "logs" / "polaris.log"` vazio; `monkeypatch.setattr("polaris.cli.logs.shutil.which", lambda name: None)`; invocar `logs view`; exit 1; stderr contém `lnav not found`.
- [ ] `test_logs_view_invokes_execvp_with_lnav_and_path`:
  - Criar log file; `monkeypatch.setattr("polaris.cli.logs.shutil.which", lambda name: "/usr/bin/lnav")`; spy em `os.execvp` (`monkeypatch.setattr("polaris.cli.logs.os.execvp", spy)`); invocar; spy chamado com `("lnav", ["lnav", str(log_path)])`. Como `execvp` é mockado (não substitui o processo), o comando retorna; verificar que `spy.call_count == 1`.
- [ ] `test_logs_tail_missing_file_exits_1`:
  - Log file não existe; invocar `logs tail`; exit 1; stderr `log file not found`.
- [ ] `test_logs_tail_invokes_execvp_with_tail_minus_F`:
  - Criar log file; spy em `os.execvp`; invocar; spy chamado com `("tail", ["tail", "-F", str(log_path)])`.
- [ ] `test_logs_subcommand_does_not_run_migrations`:
  - Spy em `polaris.db.startup.run_startup_migrations`; invocar cada um dos 3 comandos; spy `call_count == 0`.

**Convenções**

- [ ] `pytest tests/unit/observability tests/integration/cli` passa.
- [ ] `ruff check polaris tests` passa.
- [ ] Sem chamada de LLM, sem DB, sem rede.
- [ ] CLI **não** dispara `run_startup_migrations()`.
- [ ] Imports pesados ausentes — `os`, `shutil`, `pathlib.Path`, `typer` é o que basta no CLI.
- [ ] Output da CLI hardcoded em inglês.
- [ ] `current_log_path()` é a **única** fonte de verdade do path do log — `configure_logging()` consome dele após o refactor.
- [ ] `os.execvp` (não `subprocess.run`/`Popen`) para `view` e `tail` — preserva TTY e sinais.

---

## Fora do Escopo

- **`polaris logs view --filter "..."`** ou outras flags do `lnav` — fora; operador pode digitar `:filter-out` etc. dentro do `lnav` (cheat sheet do PRD §7.5.6.4 documenta).
- **`polaris logs grep <pattern>`** — fora; `lnav` cobre, `tail | grep` cobre via shell. Não duplicar.
- **`polaris logs rotate`** — fora; rotação é responsabilidade do `loguru` (configurada na feature 05).
- **`polaris logs --json`** — fora; logs do `loguru` já podem ser configurados pra JSON via env (feature 05 cobre).
- **Suporte a múltiplos arquivos** (logs antigos rotacionados) — fora; `lnav` aberto sobre `polaris.log` já permite navegação histórica via `:hide-lines-before`. Versões gzip ficam em `${DATA_DIR}/logs/` e o operador acessa direto se precisar.
- **Cores / paginador no `logs tail`** — fora; modo "useful pra script" ([§7.5.6.4](../../prd.md#7564-logs)).
- **Validação avançada de instalação do `tail`** — fora; é builtin do shell em Linux/macOS. Container Docker (Debian) tem.
- **Conteúdo do log no output** — `logs view`/`tail` **não** capturam output; passam controle direto. Por isso integration tests mockam `os.execvp` (verificam o **invocation**, não o conteúdo).
- **Comandos extras** (`logs clear`, `logs archive`, `logs stats`) — fora; PRD §7.5.6.4 só lista 3.
