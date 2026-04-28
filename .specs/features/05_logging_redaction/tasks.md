# Tasks — Feature 05: logging_redaction

## Antes de Começar

Leia antes de escrever qualquer linha:

- `.specs/features/05_logging_redaction/spec.md`
- `CLAUDE.md` — convenção "loguru é o único caminho", mensagens em inglês, redação como rede de segurança; `polaris/observability/` é infrastructure/adapter
- `.specs/prd.md` [§7.5.4 Persistência e migrations](../../prd.md#754-persistência-e-migrations) — fonte do `${DATA_DIR}/logs/polaris.log`, rotação diária, retenção 7 dias, compressão gzip
- `.specs/prd.md` [§7.5.6.4 Logs](../../prd.md#7564-logs) — confirma layout e que `lnav` consome o arquivo deste path
- `polaris/config/settings.py` (feature 01) — entender `Settings.log_level` e `Settings.data_dir`
- Documentação `loguru`: comportamentos de `rotation="00:00"`, `retention="7 days"`, `compression="gz"`, `enqueue=True`, `filter=...` (mutação de `record["message"]`)
- `.specs/state.md` — confirma deps `00_project_skeleton` (precisa do pacote `polaris.observability`)

---

## Plano de Execução

TDD aplica — funções `redact` e `configure_logging` têm comportamento determinístico testável. Dois grupos sequenciais:

- **Grupo 1 — testes** (sequencial, pausa para aprovação): `tests/unit/observability/test_redaction.py` + `test_logging.py`. Pausa.
- **Grupo 2 — implementação** (após aprovação): `redaction.py`, `logging.py`, integração no `cli/main.py`.

Sem paralelismo útil — escopo contido em 3 arquivos de produção e 2 de teste.

---

### Grupo 1 — Testes (um agente)

**Tarefa:** escrever os testes descritos no spec; não implementar redação nem configuração ainda.

1. Criar `tests/unit/observability/__init__.py` vazio.

2. `tests/unit/observability/test_redaction.py`:
   - Importação tentativa: `from polaris.observability.redaction import redact` (vai falhar até feature ser implementada — esperado).
   - `@pytest.mark.parametrize("pattern_name, sample_input, expected_marker", [...])` com casos para cada pattern obrigatório do spec:
     - `("telegram", "token=12345678:ABCDEFGHIJabcdefghijABCDEFGHIJABCDEF", "***REDACTED-TELEGRAM-TOKEN***")`
     - `("openai", "key=sk-proj-abc123def456ghi789jkl012mno345", "***REDACTED-OPENAI-KEY***")`
     - `("anthropic", "x-api-key: sk-ant-api03-aBcDeFgHiJkLmNoPqRsTuVwXyZ", "***REDACTED-ANTHROPIC-KEY***")`
     - `("gemini", "key=AIzaSyB-abc123_def456-ghi789jkl012mno345pq", "***REDACTED-GEMINI-KEY***")`
     - `("bearer", "Authorization: Bearer abc123def456ghi789jkl012mno345pqr", "***REDACTED-BEARER***")`
     - `("cpf_formatted", "doc 123.456.789-00 emitido", "***REDACTED-CPF***")`
     - `("email", "contato@exemplo.com.br", "***REDACTED-EMAIL***")`
     - `("phone_full", "+55 (11) 91234-5678", "***REDACTED-PHONE***")`
   - Em cada teste: `redacted = redact(sample_input)`; `assert sample_input not in redacted` (segredo literal sumiu); `assert expected_marker in redacted`.
   - `test_redact_none_returns_none`: `redact(None) is None`.
   - `test_redact_empty_returns_empty`: `redact("") == ""`.
   - `test_redact_idempotent`: `redact(redact("token=12345678:ABCDEFGHIJabcdefghijABCDEFGHIJABCDEF")) == redact("token=12345678:ABCDEFGHIJabcdefghijABCDEFGHIJABCDEF")`.
   - `test_redact_preserves_safe_content`: input sem nenhum dos patterns volta inalterado.
   - `test_redact_handles_multiple_secrets`: input com 2 patterns diferentes na mesma string redige ambos.

3. `tests/unit/observability/test_logging.py`:
   - Fixture `monkeypatched_data_dir(tmp_path, monkeypatch)` que seta envs (`TELEGRAM_BOT_TOKEN=fake`, `LLM_API_KEY=fake`, `DATA_DIR=str(tmp_path)`) e limpa o cache de `get_settings` (`get_settings.cache_clear()`) antes/depois.
   - `test_configure_creates_logs_dir` — chama `configure_logging()`, asseverar `(tmp_path / "logs").is_dir() is True`.
   - `test_log_redaction_applied` — `configure_logging()`; `logger.info("token=12345678:ABCDEFGHIJabcdefghijABCDEFGHIJABCDEF logged")`; ler `tmp_path / "logs" / "polaris.log"`; assertir que `12345678:ABCDEFGHIJabcdefghijABCDEFGHIJABCDEF` **não** aparece e que `***REDACTED-TELEGRAM-TOKEN***` aparece. Pode precisar de `time.sleep(0.05)` pra `enqueue=True` flushar; se for o caso, encerrar via `loguru.logger.complete()`.
   - `test_idempotent_configure` — chamar `configure_logging()` 2x; emitir uma linha única (`logger.info("unique-marker-XYZ")`); ler o arquivo e contar `"unique-marker-XYZ"` exatas → `== 1`.
   - `test_respects_log_level` — setar env `LOG_LEVEL=WARNING`, limpar cache de `get_settings`, `configure_logging()`, emitir `logger.info("hidden-info")` e `logger.warning("visible-warn")`, ler o arquivo: `hidden-info` ausente, `visible-warn` presente.
   - `test_emits_self_log_on_configure` — após `configure_logging()`, arquivo contém `"logging configured"` (validação da linha self-emitida do spec).

4. **Parar após criar testes.** Aguardar aprovação.

---

### Grupo 2 — Implementação (um agente, após aprovação)

**Tarefa:** implementar redação e configuração até todos os testes passarem.

1. Criar `polaris/observability/redaction.py`:
   - Compilar `_PATTERNS: list[tuple[re.Pattern, str]]` na ordem do spec — a ordem importa porque alguns patterns são supersets (Bearer pode capturar o final de uma key).
   - Função `apply_patterns(text: str) -> str` aplica `pattern.sub(replacement, text)` em sequência.
   - Função `redact(text: str | None) -> str | None` é wrapper: `None` → `None`, `""` → `""`, senão `apply_patterns(text)`.
   - Patterns exatos do spec; usar `re.IGNORECASE` apenas onde declarado (Bearer); Gemini key começa com `AIza` literal (case-sensitive).
   - Sem `re.MULTILINE` ou `re.DOTALL` salvo onde necessário.

2. Criar `polaris/observability/logging.py`:
   ```python
   import sys
   from pathlib import Path
   from loguru import logger
   from polaris.config import get_settings
   from polaris.observability.redaction import redact

   _LOG_FORMAT = "{time:YYYY-MM-DD HH:mm:ss.SSS!UTC} | {level: <8} | {name}:{function}:{line} | {message}"

   def _redaction_filter(record):
       record["message"] = redact(record["message"])
       for key, value in list(record["extra"].items()):
           if isinstance(value, str):
               record["extra"][key] = redact(value)
       return True

   def configure_logging() -> None:
       settings = get_settings()
       logs_dir = settings.data_dir / "logs"
       logs_dir.mkdir(parents=True, exist_ok=True)
       logger.remove()
       logger.add(sys.stdout, level=settings.log_level, format=_LOG_FORMAT, filter=_redaction_filter)
       logger.add(
           logs_dir / "polaris.log",
           level=settings.log_level,
           format=_LOG_FORMAT,
           filter=_redaction_filter,
           rotation="00:00",
           retention="7 days",
           compression="gz",
           enqueue=True,
       )
       logger.info("logging configured: level={}, file={}, rotation=daily, retention=7d", settings.log_level, logs_dir / "polaris.log")
   ```

3. Atualizar `polaris/observability/__init__.py`:
   ```python
   from polaris.observability.logging import configure_logging
   from polaris.observability.redaction import redact
   __all__ = ["configure_logging", "redact"]
   ```

4. Modificar `polaris/cli/main.py`:
   - No callback raiz do Typer (após o processamento eager de `--version`/`--help`), adicionar:
     ```python
     from polaris.observability import configure_logging
     configure_logging()
     ```
   - Documentar em uma linha por que: configuração inicial para subcomandos reais, sem criar `${DATA_DIR}/logs/` em `polaris --version` ou `polaris --help`.

5. Validar:
   - `pytest tests/unit/observability -v` — todos os testes passam.
   - `ruff check polaris tests` passa.

**Convenções obrigatórias:**

- Nunca usar `print()` no código de produção; sempre `logger.info|warning|error`.
- Mensagens de log em **inglês** (logs hardcoded conforme [§5.6.4](../../prd.md#564-localização-i18n)).
- Nunca logar `Settings()` cru — sempre passar pelos campos explícitos. Se necessário logar config, expor um helper `get_settings_summary()` em feature futura que omite tokens; por enquanto, confiar no filtro de redação como rede de segurança.
- Testes que mexem em sinks do `loguru` devem encerrar com `logger.remove()` no teardown (fixture `autouse`) para não vazar handlers entre testes.

---

## Condição de Conclusão

- Todos os critérios de aceitação do `spec.md` satisfeitos.
- `pytest tests/unit/observability` passa.
- `ruff check polaris tests` passa.
- Atualizar `.specs/state.md`: setar `05_logging_redaction` para `concluida`.
