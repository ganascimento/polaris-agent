# Feature 05 — logging_redaction

## Objetivo

Configurar `loguru` como o **único caminho** de logging do Polaris ([§7.2](../../prd.md#72-stack-técnica), [§7.5.4](../../prd.md#754-persistência-e-migrations)): saída simultânea em **stdout** (capturada por `docker logs`) e em **arquivo rotativo** em `${DATA_DIR}/logs/polaris.log` com rotação diária à meia-noite, retenção de 7 dias e compressão `gzip` dos antigos. O nível mínimo é controlado por `Settings.log_level`.

Essencial: toda mensagem de log passa por um **filtro de redação** que remove valores sensíveis antes da escrita — API keys (de qualquer dos 3 providers LLM), tokens do Telegram, valores de `LLM_API_KEY`/`TELEGRAM_BOT_TOKEN` que aparecem em prompts ou chamadas e PII básica (CPF, e-mail, telefone). Sem essa redação, qualquer linha de log com um stack trace exibindo a config carregada vazaria credenciais para `docker logs` (e potencialmente para qualquer agregador externo).

A feature destrava **todas as outras features** que escrevem log: parser, classificador, gateway de autorização, scheduler de alertas, debate, CLI. Sem isso, cada feature reinventaria sua configuração de logging.

---

## Referência nos Specs

- CLAUDE.md: "Logging" em Convenções de código (`loguru` é o único caminho, mensagens em inglês, redação como rede de segurança); `polaris/observability/` é infrastructure/adapter
- prd.md: [§7.2 Stack técnica](../../prd.md#72-stack-técnica), [§7.5.4 Persistência e migrations](../../prd.md#754-persistência-e-migrations) (define stdout + arquivo rotativo + 7 dias + gzip), [§7.5.6.4 Logs](../../prd.md#7564-logs) (confirma `${DATA_DIR}/logs/polaris.log` como caminho oficial)
- schema.md: — (logging não toca DB)
- tools.md: —
- use_cases.md: §11 (robustez — `loguru` com rotação + redação de segredos)

---

## Arquivos Envolvidos

**Criar:**

- `polaris/observability/__init__.py` — re-exporta `configure_logging`, `redact`
- `polaris/observability/logging.py` — `configure_logging()` que aplica sinks de stdout + arquivo, `redact(text: str) -> str` (função pura, exposta separada para uso em testes/CLI)
- `polaris/observability/redaction.py` — patterns de redação compilados como `re.Pattern`, função `apply_patterns(text)` separada do filtro pra reuso
- `tests/unit/observability/__init__.py`
- `tests/unit/observability/test_redaction.py`
- `tests/unit/observability/test_logging.py`

**Modificar:**

- `polaris/cli/main.py` — chamar `configure_logging()` no callback raiz do Typer, após `load_dotenv()` e depois do processamento eager de `--version`/`--help`, para evitar criar `${DATA_DIR}/logs/` em comandos informativos

---

## Critérios de Aceitação

**Configuração de sinks**

- [ ] `polaris.observability.configure_logging()` é idempotente — chamar 2x não duplica handlers (remove sinks anteriores via `loguru.logger.remove()` antes de adicionar)
- [ ] Sink **stdout**: `loguru.logger.add(sys.stdout, level=settings.log_level, format=<formato canônico>, filter=<filtro de redação>)`
- [ ] Sink **arquivo**: `loguru.logger.add(f"{settings.data_dir}/logs/polaris.log", rotation="00:00", retention="7 days", compression="gz", level=settings.log_level, format=<formato canônico>, filter=<filtro de redação>, enqueue=True)`
- [ ] `enqueue=True` no sink de arquivo — necessário para safety com APScheduler (multi-thread) e telegram async
- [ ] Diretório `${DATA_DIR}/logs/` é criado pelo `configure_logging()` se não existir (`Path(...).mkdir(parents=True, exist_ok=True)`)
- [ ] Formato canônico inclui: `timestamp ISO-8601` com timezone, `level`, `module:function:line`, `message`. Ex.: `{time:YYYY-MM-DD HH:mm:ss.SSS!UTC} | {level: <8} | {name}:{function}:{line} | {message}`
- [ ] Nível mínimo respeita `Settings.log_level` (`DEBUG`, `INFO`, `WARNING`, `ERROR`)

**Redação — patterns obrigatórios**

- [ ] **Telegram bot token** (formato `<digits>:<base64ish>`): regex `\b\d{8,12}:[A-Za-z0-9_-]{30,40}\b` → `***REDACTED-TELEGRAM-TOKEN***`
- [ ] **OpenAI key**: `sk-(?:proj-)?[A-Za-z0-9_-]{20,}` → `***REDACTED-OPENAI-KEY***`
- [ ] **Anthropic key**: `sk-ant-[A-Za-z0-9_-]{20,}` → `***REDACTED-ANTHROPIC-KEY***`
- [ ] **Gemini / Google key**: `AIza[0-9A-Za-z_-]{30,}` → `***REDACTED-GEMINI-KEY***`
- [ ] **Generic Bearer token**: `(?i)\bBearer\s+[A-Za-z0-9._\-+/=]{20,}` → `Bearer ***REDACTED-BEARER***`
- [ ] **CPF brasileiro**: `\b\d{3}\.\d{3}\.\d{3}-\d{2}\b` → `***REDACTED-CPF***`
- [ ] **E-mail**: `\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Z|a-z]{2,}\b` → `***REDACTED-EMAIL***`
- [ ] **Telefone BR** (`+55 (DDD) NNNNN-NNNN`, `(DDD) NNNNN-NNNN`, `DDDNNNNNNNNN`): `\b(?:\+?55\s?)?(?:\(?\d{2}\)?\s?)?9?\d{4}-?\d{4}\b` → `***REDACTED-PHONE***`. Se houver alta taxa de falso positivo (ex.: capturar números de valor monetário), restringir o padrão e registrar a decisão em `.specs/notes.md`.
- [ ] **CPF "11 dígitos seguidos"**: não aplicar pattern naked `\d{11}` no MVP; ele causa falsos positivos demais. Se houver demanda, implementar matching contextual próximo a markers como `cpf`/`documento` e registrar a decisão em `.specs/notes.md`.

**Redação — comportamento**

- [ ] `redact(text: str) -> str` aplica todos os patterns em ordem; idempotente (chamar 2x não muda o resultado depois da 1ª passagem)
- [ ] `redact(None)` retorna `None`; `redact("")` retorna `""`
- [ ] Filtro de loguru aplica `redact` à `record["message"]` (mensagem formatada) **e** a cada arg de `record["extra"]` antes do format final — usar `loguru`'s `patcher` ou `filter` que muta `record["message"]` (se o filtro retornar `True`, a linha passa; se mutar `record`, a mutação persiste para todos os sinks)
- [ ] Nenhuma das 11 envs com valor sensível (`TELEGRAM_BOT_TOKEN`, `LLM_API_KEY`) aparece em log mesmo se um dev fizer `logger.info(f"settings: {settings}")` — Pydantic `BaseSettings` exibe values; o filtro pega o valor real antes de gravar

**Idempotência e ciclo de vida**

- [ ] Quando `configure_logging()` é chamada, ela emite ela mesma uma linha `logger.info("logging configured: stdout level={}, file={}, rotation=daily, retention=7d", ...)` para validar via test
- [ ] Após `configure_logging()`, qualquer `from loguru import logger; logger.info(...)` no resto do código vai escrever em ambos os sinks com redação aplicada — sem necessidade de reconfigurar por módulo

**Testes**

- [ ] `tests/unit/observability/test_redaction.py` — paramétrico cobrindo cada pattern: input contendo o segredo → output contém o token de redação correspondente; segredo não aparece literal
- [ ] `tests/unit/observability/test_redaction.py::test_redact_idempotent` — `redact(redact(x)) == redact(x)`
- [ ] `tests/unit/observability/test_logging.py::test_configure_creates_logs_dir` — apontar `Settings.data_dir` para `tmp_path`, chamar `configure_logging`, asseverar que `tmp_path/logs/` existe
- [ ] `tests/unit/observability/test_logging.py::test_log_redaction_applied` — chamar `configure_logging`, `logger.info("token=12345678:ABCDEFGHIJabcdefghijABCDEFGHIJABCDEF")` (formato bot token), capturar arquivo de log resultante, asseverar que o token literal **não** aparece e que `***REDACTED-TELEGRAM-TOKEN***` aparece
- [ ] `tests/unit/observability/test_logging.py::test_idempotent_configure` — chamar `configure_logging` 2x, gerar uma linha, asseverar que aparece **uma vez** no arquivo (não duplicada)
- [ ] `tests/unit/observability/test_logging.py::test_respects_log_level` — `monkeypatch` setando `LOG_LEVEL=WARNING`, chamar `configure_logging`, gerar `logger.info(...)` e `logger.warning(...)`, asseverar que só o WARNING aparece
- [ ] `pytest tests/unit/observability` passa
- [ ] `ruff check polaris tests` passa

---

## Fora do Escopo

- TUI viewer `lnav` — instalado pela feature [`02_dockerfile_system_deps`](../02_dockerfile_system_deps/spec.md). A CLI `polaris logs view/tail/path` ([feature `68_cli_logs`](../../state.md)) que abre `lnav` é onde o consumo do log acontece.
- Estruturação JSON do log (logfmt, JSON-lines) — fora do MVP. Se houver demanda futura por integração com agregador externo, registrar em `.specs/notes.md`.
- Tracing distribuído (`opentelemetry`) — fora do MVP.
- Redação de PII em DB (não escrever PII em colunas) — diferente concern; cada feature de ingestão decide o que normaliza/persiste.
- Crypto at-rest do log file — fora do MVP por [§7.5.8](../../prd.md#758-modelo-de-segurança).
- Suporte a níveis customizados do `loguru` (TRACE, SUCCESS) — usar só os 4 padrões mapeados em `Settings.log_level`.
- Auditoria estruturada (event log para compliance) — fora do MVP.
