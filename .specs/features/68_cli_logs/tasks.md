# Tasks — Feature 68: cli_logs

## Antes de Começar

Leia antes de escrever qualquer linha:

- `.specs/features/68_cli_logs/spec.md`
- `CLAUDE.md`:
  - "Camadas — controller / service / domain / repository" — CLI = controller magro
  - "Convenções de código / Estilo" — output da CLI **hardcoded em inglês**
  - "Convenções de código / Defensive programming" — checagem de fronteira (arquivo existe, lnav no PATH) é necessária aqui (boundary com SO)
- `.specs/prd.md` [§7.5.6.4 Logs](../../prd.md#7564-logs) — comandos canônicos + cheat sheet do `lnav`
- `.specs/prd.md` [§7.5.4 Persistência e migrations](../../prd.md#754-persistência-e-migrations) — layout do `/data` (path do log)
- `polaris/observability/logging.py` (feature 05) — onde `polaris.log` é escrito; refactor consome `current_log_path()` depois desta feature
- `polaris/cli/users.py` (feature 15) e `polaris/cli/llm.py` (feature 16) — padrões de Typer admin
- `polaris/cli/main.py` (features 00/06) — onde registrar `app.add_typer(logs_app, name="logs")`
- `Dockerfile` (feature 02) — confirmar que `lnav` está instalado no container
- `tests/integration/cli/test_cli_users.py` (feature 15) — fixture exemplar
- `.specs/notes.md` — Padrões reutilizáveis: "Subcomandos administrativos da CLI não disparam `run_startup_migrations`"
- `.specs/state.md` — confirma deps `05`, `02`

Não ler:

- Specs de features 67/69 — independentes na implementação.
- `polaris/llm/`, `polaris/debate/`, `polaris/cards/` etc. — esta feature é puramente CLI/SO, sem LLM nem DB.

---

## Plano de Execução

TDD aplica (mesmo sendo CLI fina — invocação correta de `os.execvp` é o testável). **Dois grupos sequenciais**:

- **Grupo 1 — testes** (sequencial, **pausa para aprovação**): unit do `current_log_path` + integration dos 3 comandos da CLI (com `os.execvp` e `shutil.which` patcháveis).
- **Grupo 2 — implementação** (após aprovação): helper de path + sub-app + registro + refactor de `configure_logging`.

---

### Grupo 1 — Testes (um agente)

**Tarefa:** escrever todos os testes sem implementar produção.

1. Estrutura:
   - `tests/unit/observability/__init__.py` (criar se não existir).
   - `tests/integration/cli/__init__.py` já existe.

2. `tests/unit/observability/test_log_path.py`:
   - `test_current_log_path_uses_data_dir`:
     - `monkeypatch.setenv("DATA_DIR", "/tmp/polaris-cli-logs")`; `monkeypatch.setenv("TELEGRAM_BOT_TOKEN","x")`; `monkeypatch.setenv("LLM_API_KEY","x")`; `from polaris.config import get_settings; get_settings.cache_clear()`.
     - `from polaris.observability import current_log_path`.
     - `assert current_log_path() == Path("/tmp/polaris-cli-logs/logs/polaris.log")`.
   - `test_current_log_path_does_not_create_dir`:
     - `monkeypatch.setenv("DATA_DIR", str(tmp_path))`; `get_settings.cache_clear()`.
     - Chamar `current_log_path()`; `(tmp_path / "logs").exists() is False`.

3. `tests/integration/cli/test_cli_logs.py`:
   - Fixture `_cli_env(tmp_path, monkeypatch)`:
     - `monkeypatch.setenv("DATA_DIR", str(tmp_path))`; `TELEGRAM_BOT_TOKEN`/`LLM_API_KEY` falsos.
     - `from polaris.config import get_settings; get_settings.cache_clear()` antes e depois (`yield`).
   - Helper `_make_log(tmp_path) -> Path`: cria `tmp_path / "logs" / "polaris.log"` vazio (com `mkdir(parents=True)`), retorna o path.
   - Casos:
     - `test_logs_path_prints_data_dir_log_path`: `runner.invoke(app, ["logs","path"])`; exit 0; `result.output.strip() == str(tmp_path / "logs" / "polaris.log")`.
     - `test_logs_path_works_when_log_missing`: log file não criado; exit 0; output ainda correto.
     - `test_logs_view_missing_file_exits_1`: sem `_make_log`; `runner.invoke(app,["logs","view"])`; exit 1; `"log file not found"` em `result.output` (CliRunner combina stdout+stderr por padrão; usar `mix_stderr=True` que é default ou checar `.stdout`/`.stderr` se separar).
     - `test_logs_view_lnav_missing_exits_1`: `_make_log`; `monkeypatch.setattr("polaris.cli.logs.shutil.which", lambda name: None)`; invocar; exit 1; `"lnav not found"` em output.
     - `test_logs_view_invokes_execvp_with_lnav_and_path`:
       - `log_path = _make_log(tmp_path)`.
       - `monkeypatch.setattr("polaris.cli.logs.shutil.which", lambda name: "/usr/bin/lnav")`.
       - `recorded: list = []`; `def fake_exec(file, args): recorded.append((file, args))`; `monkeypatch.setattr("polaris.cli.logs.os.execvp", fake_exec)`.
       - `runner.invoke(app, ["logs","view"])`.
       - `assert recorded == [("lnav", ["lnav", str(log_path)])]`.
     - `test_logs_tail_missing_file_exits_1`: análogo ao `view_missing_file`.
     - `test_logs_tail_invokes_execvp_with_tail_minus_F`:
       - `_make_log`; `monkeypatch.setattr("polaris.cli.logs.os.execvp", fake_exec)`.
       - `runner.invoke(app, ["logs","tail"])`.
       - `assert recorded == [("tail", ["tail", "-F", str(log_path)])]`.
     - `test_logs_subcommand_does_not_run_migrations`:
       - `spy = MagicMock()`; `monkeypatch.setattr("polaris.db.startup.run_startup_migrations", spy)`.
       - Para cada subcomando (`path`, `view`, `tail`): mockar `os.execvp` e `shutil.which` quando necessário; invocar; ao final `assert spy.call_count == 0`.

4. Convenções:
   - `os.execvp` precisa ser **monkeypatched** porque caso contrário substitui o processo de teste (kill).
   - `shutil.which` monkeypatched para evitar dependência do ambiente de teste.
   - Não criar log com conteúdo real — testes verificam **invocação**, não output.

5. **Parar após criar testes.** Aguardar aprovação.

---

### Grupo 2 — Implementação (um agente, após aprovação)

**Tarefa:** implementar helper, CLI e refactor pequeno em `configure_logging`.

1. Criar `polaris/observability/log_path.py`:

   ```python
   from pathlib import Path

   from polaris.config import get_settings


   def current_log_path() -> Path:
       return get_settings().data_dir / "logs" / "polaris.log"
   ```

2. Modificar `polaris/observability/__init__.py`:

   ```python
   from polaris.observability.log_path import current_log_path
   from polaris.observability.logging import configure_logging
   from polaris.observability.redaction import redact

   __all__ = ["configure_logging", "current_log_path", "redact"]
   ```

3. Refactor pequeno em `polaris/observability/logging.py`:
   - Substituir o cálculo inline `logs_dir = settings.data_dir / "logs"; logs_dir / "polaris.log"` por:
     ```python
     from polaris.observability.log_path import current_log_path
     log_path = current_log_path()
     log_path.parent.mkdir(parents=True, exist_ok=True)
     ```
   - Manter as duas chamadas a `logger.add(...)` apontando para `log_path`.
   - **Não** mudar o resto de `configure_logging` — só consome `current_log_path()` em vez de `settings.data_dir / "logs" / "polaris.log"` direto.
   - Verificar via grep que apenas `configure_logging` continua importando `current_log_path` (e o CLI da nova feature).

4. Criar `polaris/cli/logs.py`:

   ```python
   import os
   import shutil

   import typer

   from polaris.observability import current_log_path

   logs_app = typer.Typer(
       no_args_is_help=True,
       add_completion=False,
       help="Inspect Polaris logs.",
   )


   @logs_app.command("path")
   def logs_path() -> None:
       """Print the absolute path to the current log file."""
       typer.echo(str(current_log_path()))


   @logs_app.command("view")
   def logs_view() -> None:
       """Open the current log in lnav (TUI)."""
       path = current_log_path()
       if not path.exists():
           typer.echo(f"log file not found: {path}", err=True)
           raise typer.Exit(code=1)
       if shutil.which("lnav") is None:
           typer.echo(
               "lnav not found on PATH; install lnav or use 'polaris logs tail'",
               err=True,
           )
           raise typer.Exit(code=1)
       os.execvp("lnav", ["lnav", str(path)])


   @logs_app.command("tail")
   def logs_tail() -> None:
       """Tail the current log (tail -F; follows rotation)."""
       path = current_log_path()
       if not path.exists():
           typer.echo(f"log file not found: {path}", err=True)
           raise typer.Exit(code=1)
       os.execvp("tail", ["tail", "-F", str(path)])
   ```

5. Modificar `polaris/cli/main.py`:

   ```python
   from polaris.cli.logs import logs_app
   ...
   app.add_typer(logs_app, name="logs")
   ```

   Confirmar que o comentário sobre admin subcommands não rodando migrations cobre `logs`.

6. Validar:
   - `pytest tests/unit/observability tests/integration/cli` passa.
   - `pytest` (suíte completa) passa.
   - `ruff check polaris tests` limpo.
   - Smoke manual:
     - `polaris logs path` imprime caminho.
     - `polaris logs tail` (com algum log existente) sobe `tail -F`.
     - `polaris logs view` (com `lnav` instalado) abre TUI; sem `lnav` → mensagem clara.

**Convenções obrigatórias:**

- Código em inglês; output da CLI em inglês.
- Subcomando `logs` **não** dispara `run_startup_migrations()`.
- `os.execvp` (não `subprocess.run`/`Popen`) para `view` e `tail` — preserva TTY e sinais.
- `current_log_path()` é a **única** fonte de verdade — `configure_logging` passa a consumir dele.
- Sem `try/except` capturando broad — só validação explícita de fronteira (path existe, lnav no PATH).

---

## Condição de Conclusão

- Todos os critérios de aceitação do `spec.md` satisfeitos.
- `pytest` passa.
- `ruff check polaris tests` passa.
- Smoke manual confirma os 3 comandos do PRD §7.5.6.4: `view`, `tail`, `path`.
- Atualizar `.specs/state.md`: setar `68_cli_logs` para `concluida`.
- Registrar em `.specs/notes.md` apenas se algo cross-feature emergir (ex.: limitação real do `os.execvp` em algum ambiente). Caso contrário, **não escrever**.
