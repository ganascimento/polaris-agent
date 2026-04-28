# Tasks — Feature 07: telegram_long_polling

## Antes de Começar

Leia antes de escrever qualquer linha:

- `.specs/features/07_telegram_long_polling/spec.md` — esta feature
- `CLAUDE.md` — `polaris/bot/` é controller (camada de entrypoint); handlers são finos (validam shape, chamam service, formatam resposta) e **não** podem importar slices DDD (`expenses/`, `cards/`, `forecasts/`); decisão de manter `audio/` separado de `bot/` continua valendo (não criar nada em `audio/` aqui)
- `.specs/prd.md` [§7.1 Componentes](../../prd.md#71-componentes) — entender a posição do bot na pirâmide (camada de entrada)
- `.specs/prd.md` [§7.5.5 Telegram via long-polling](../../prd.md#755-telegram-via-long-polling) — fonte da decisão de long-polling outbound
- `.specs/prd.md` [§7.5.8 Modelo de segurança](../../prd.md#758-modelo-de-segurança) — zero portas expostas (verificação por configuração, não por teste de rede)
- `polaris/cli/main.py` — comando `run` atual (stub `signal.pause()` herdado da feature 06) que será substituído
- `polaris/config/settings.py` (feature 01) — `Settings.telegram_bot_token` já validado como obrigatório
- `polaris/observability/logging.py` (feature 05) — `redact_secrets` cobre tokens; entender o sink para usar nos asserts de redaction
- `.specs/state.md` — confirma deps `00`, `05`, `06_startup_migration_backup`

Não ler:

- Specs de bloco 1.4 (`33_tool_loader_dispatcher` e descendentes) — ortogonal a esta feature; o handler aqui é stub.
- Specs de áudio (bloco 1.5) — `audio/` é camada separada.

---

## Plano de Execução

TDD aplica — handlers e wrapper têm comportamento determinístico testável (mensagem fixa, redaction de token, kwargs de `run_polling`). Dois grupos sequenciais; sem paralelismo útil porque os arquivos são interdependentes (sender é consumido pelo handler que é registrado pelo runner).

- **Grupo 1 — testes** (sequencial, **pausa para aprovação**): `tests/integration/bot/test_runner.py`. Pausa.
- **Grupo 2 — implementação** (após aprovação): `polaris/bot/sender.py`, `polaris/bot/handlers.py`, `polaris/bot/runner.py`, ajuste em `polaris/cli/main.py`, re-export em `polaris/bot/__init__.py`.

---

### Grupo 1 — Testes (um agente)

**Tarefa:** escrever `tests/integration/bot/test_runner.py` cobrindo cada critério do spec — sem implementar nada em `polaris/bot/`. Os testes devem falhar com `ImportError` ou `AttributeError` antes da implementação.

1. Criar `tests/integration/bot/__init__.py` vazio.

2. Criar `tests/integration/bot/test_runner.py`. Imports:
   ```python
   import asyncio
   from unittest.mock import AsyncMock, MagicMock

   import pytest
   from telegram import Update, Chat, Message
   from telegram.ext import Application, MessageHandler

   from polaris.bot import handlers, runner, sender
   ```

3. Casos de teste a cobrir:

   - `test_application_builder_uses_token_from_settings` — `monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "fake-token-123")`; limpar cache de `get_settings`; chamar helper que instancia o `Application` (`runner._build_application()` ou similar — definir nome no Grupo 2 e ajustar). Assertir `application.bot.token == "fake-token-123"`.

   - `test_register_handlers_adds_single_message_handler` — criar `Application` com token fake; chamar `handlers.register_handlers(application)`; assertir que `application.handlers[0]` tem **exatamente 1** elemento, do tipo `MessageHandler`, e que o `filters` é `filters.ALL` (verificar via `repr` ou atributo `.filters`).

   - `test_handle_message_sends_fixed_reply` — construir `Update` simulado com `effective_chat = Chat(id=123, type="private")` e `message = Message(...)`; criar `context = MagicMock()` com `context.bot.send_message = AsyncMock()`; `await handlers.handle_message(update, context)`; assertir `context.bot.send_message` chamado com `chat_id=123` e `text` contendo a substring `"polaris bot is online"` e `"feature 08"`.

   - `test_handle_message_no_chat_logs_warning_and_returns` — `Update` cujo `effective_chat` é `None`; `context.bot.send_message` mock; chamar handler; assertir `context.bot.send_message` **não** chamado; capturar log via `loguru` sink em memória e assertir nível `WARNING` com chave `"no chat"` ou similar.

   - `test_handle_message_handles_non_text_messages` — `Update` com `effective_chat.id = 7` mas sem `message.text` (foto/áudio simulado); chamar handler; assertir mesma resposta fixa enviada — handler **não** filtra por tipo nesta feature.

   - `test_send_message_logs_chat_id_and_length_only` — instalar sink loguru em memória capturando `INFO`; `await sender.send_message(bot_mock, 42, "secret payload here")`; assertir que alguma linha contém `"chat_id=42"` **e** `"len=19"`; **nenhuma** linha contém `"secret payload here"`.

   - `test_send_message_propagates_telegram_error` — `bot_mock.send_message = AsyncMock(side_effect=telegram.error.NetworkError("boom"))`; `with pytest.raises(telegram.error.NetworkError)`: `await sender.send_message(bot_mock, 1, "x")`.

   - `test_run_polling_called_without_webhook_args` — patchar `Application.run_polling` para um `MagicMock` que registra os kwargs e retorna imediatamente; chamar `runner.run_bot()`; assertir que `run_polling` foi chamado e que **nenhum** dos kwargs `webhook_url`, `listen`, `port`, `url_path` está presente.

   - `test_run_bot_logs_shutdown_message` — mesmo setup do teste anterior; capturar logs; após `runner.run_bot()` retornar, assertir linha `"polaris bot shutdown complete"` em nível `INFO`.

   - `test_token_redacted_in_logs` — emitir manualmente `logger.info("calling https://api.telegram.org/bot1234567890:ABCDEFghIJKlmnoPQrstuvWXYZ-1234567890/getUpdates")`; capturar saída; assertir que o token literal não aparece (substituído por `***`/`<redacted>` conforme implementação da feature 05).

   - `test_run_bot_sync_wraps_runner` — patchar `runner.run_bot` para um `MagicMock`; chamar `runner.run_bot_sync()`; assertir que `runner.run_bot` foi chamada exatamente uma vez.

4. Convenções dos testes:
   - Usar `pytest.mark.asyncio` no escopo necessário (ou `asyncio_mode = "auto"` configurado no `pyproject.toml` da feature 00 já cobre).
   - Nenhum teste pode tocar `api.telegram.org` real — `Application.run_polling` é sempre patchado; `Bot` é sempre mock.
   - Usar `monkeypatch.setenv` + `get_settings.cache_clear()` em fixture local para não vazar token entre testes.
   - **Não** usar `respx` para Telegram (PTB usa próprio HTTP client; mockar via `Application`/`Bot` mocks é mais barato e determinístico).
   - **Não** importar `polaris.llm`, `polaris.conversation` ou qualquer slice DDD — feature ainda não cabeada.

5. **Parar após criar testes.** Aguardar aprovação do usuário.

---

### Grupo 2 — Implementação (um agente, após aprovação)

**Tarefa:** implementar `polaris/bot/sender.py`, `polaris/bot/handlers.py`, `polaris/bot/runner.py` e ajustar o comando `run` em `polaris/cli/main.py` até todos os testes passarem.

1. Criar `polaris/bot/sender.py`:
   ```python
   from loguru import logger
   from telegram import Bot


   async def send_message(bot: Bot, chat_id: int, text: str) -> None:
       logger.info("telegram outbound: chat_id={} len={}", chat_id, len(text))
       await bot.send_message(chat_id=chat_id, text=text)
   ```
   Não capturar exceções. Não logar `text`.

2. Criar `polaris/bot/handlers.py`:
   ```python
   from loguru import logger
   from telegram import Update
   from telegram.ext import Application, ContextTypes, MessageHandler, filters

   from polaris.bot.sender import send_message

   _STUB_REPLY = "polaris bot is online (auth gateway pending — feature 08)"


   async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
       chat = update.effective_chat
       if chat is None:
           logger.warning("telegram inbound without effective_chat: update_id={}", update.update_id)
           return
       await send_message(context.bot, chat.id, _STUB_REPLY)


   def register_handlers(application: Application) -> None:
       application.add_handler(MessageHandler(filters.ALL, handle_message))
   ```

3. Criar `polaris/bot/runner.py`:
   ```python
   from loguru import logger
   from telegram.ext import Application, ApplicationBuilder

   from polaris.bot.handlers import register_handlers
   from polaris.config import get_settings


   def _build_application() -> Application:
       settings = get_settings()
       return ApplicationBuilder().token(settings.telegram_bot_token).build()


   def run_bot() -> None:
       application = _build_application()
       register_handlers(application)
       logger.info("polaris bot starting (long-polling)")
       try:
           application.run_polling()
       finally:
           logger.info("polaris bot shutdown complete")


   def run_bot_sync() -> None:
       run_bot()
   ```
   `run_polling` é bloqueante/síncrono na PTB v20+ e deve ser chamado sem `webhook_url`/`listen`/`port`/`url_path`. **Não** sobrepor handlers de sinal — PTB já cuida.

4. Atualizar `polaris/bot/__init__.py`:
   ```python
   from polaris.bot.runner import run_bot, run_bot_sync

   __all__ = ["run_bot", "run_bot_sync"]
   ```

5. Modificar `polaris/cli/main.py::run_command`:
   - Substituir bloco `logger.info("polaris run: bot and scheduler will start here in features 07/45")` + `import signal; signal.pause()` por:
     ```python
     from polaris.bot import run_bot_sync
     try:
         run_bot_sync()
     except Exception as err:
         raise typer.Exit(code=1) from err
     ```
   - Manter o `try/except` em volta de `run_startup_migrations()` exatamente como está; o novo `try/except` envolve apenas o bot (auto-migrate falhou ≠ bot falhou).
   - Importar `run_bot_sync` lazy dentro da função (não no topo do módulo) — preserva o tempo de startup do `polaris --version` e `polaris users add` (subcomandos que **não** sobem o bot).

6. Validar:
   - `pytest tests/integration/bot -v` — todos os testes passam.
   - `pytest` — suíte completa continua passando.
   - `ruff check polaris tests` — limpo.
   - Smoke manual (com `.env` real preenchido): `polaris run` → enviar mensagem ao bot pelo Telegram → receber resposta `"polaris bot is online (auth gateway pending — feature 08)"` → `Ctrl+C` → log `"polaris bot shutdown complete"` → exit code 0.

**Convenções obrigatórias:**

- Código em inglês (módulos, funções, variáveis). Nenhum identificador em pt-BR.
- `loguru` para todo log; **nunca** `print()`, **nunca** `logging` da stdlib (PTB usa `logging` internamente — não mexer; o sink configurado pela feature 05 captura via interceptor se for o caso, mas isso não é problema desta feature).
- Sem comentários explicando o óbvio. Comentário só em decisão não-óbvia (ex.: "import lazy preserva tempo de startup do CLI" pode ficar como uma linha curta acima do import dentro de `run_command`).
- Sem docstrings em funções triviais; o Typer help já cobre o `run`.
- **Não** capturar `telegram.error.TelegramError` em `sender` — propagar é a regra (feature 1.4 decidirá retry policy).
- **Não** misturar Pydantic com domínio — handler é controller puro, não tem estado nem entidade.
- **Não** persistir nada no DB — `conversation_session` fica para feature 40.

---

## Condição de Conclusão

- Todos os critérios de aceitação do `spec.md` satisfeitos.
- `pytest tests/integration/bot` passa.
- `ruff check polaris tests` passa.
- `polaris run` sobe bot real (validação manual com `.env` preenchido) e responde com a string fixa.
- Atualizar `.specs/state.md`: setar `07_telegram_long_polling` para `concluida`.
- Registrar em `.specs/notes.md` (seção "Decisões de Implementação") qualquer descoberta sobre PTB v20+ que vá impactar features 08 / bloco 1.4 (ex.: como o `Application.run_polling` lida com SIGTERM, comportamento do `update_queue` em backpressure).
