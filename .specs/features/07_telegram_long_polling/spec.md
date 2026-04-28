# Feature 07 — telegram_long_polling

## Objetivo

Subir o **bot do Telegram via long-polling** dentro do container Polaris e cabear o ciclo de vida no comando `polaris run` (substituindo o stub `signal.pause()` herdado da feature 06). O bot é o **único canal de I/O com o usuário** ([§7.1](../../prd.md#71-componentes), [§7.5.5](../../prd.md#755-telegram-via-long-polling)) — sem ele rodando, nenhum fluxo conversacional do MVP funciona. A escolha por long-polling implica **zero portas expostas** ([§7.5.8](../../prd.md#758-modelo-de-segurança)): tráfego sai do container pra `api.telegram.org`, nunca entra.

Esta feature entrega o **esqueleto da camada I/O**: inicialização do `Application` do `python-telegram-bot` v20+, registro de um base handler (eco-stub), wrapper `send_message` central com redaction de logs, e integração no `polaris run` (auto-migrate → start bot → bloqueia até SIGINT/SIGTERM). **Não cobre** autorização (feature [`08_auth_gateway_bootstrap`](../08_auth_gateway_bootstrap/spec.md)), nem orquestração LLM (bloco 1.4), nem áudio (bloco 1.5). A intenção é que o bot **suba e responda** com uma mensagem fixa para qualquer texto, comprovando que o token funciona, o long-polling se mantém vivo, e o ciclo de shutdown é limpo.

Destrava: feature 08 (gateway plugado no fluxo de mensagem), feature 17 (README pode instruir a interação real com o bot), e todo o bloco 1.4 (handlers reais consomem o `Application` montado aqui).

---

## Referência nos Specs

- CLAUDE.md: "Estrutura de pastas desejada" → `polaris/bot/` (Telegram I/O — handlers, gateway, send_message); "Camadas — controller / service / domain / repository" — handlers do bot são **controllers** (boundary transacional, sem regra de negócio); "Stack" — `python-telegram-bot >= 20` (async)
- prd.md: [§7.1 Componentes](../../prd.md#71-componentes), [§7.2 Stack técnica](../../prd.md#72-stack-técnica), [§7.5.5 Telegram via long-polling](../../prd.md#755-telegram-via-long-polling), [§7.5.8 Modelo de segurança](../../prd.md#758-modelo-de-segurança), [§8 Requisitos não-funcionais](../../prd.md#8-requisitos-não-funcionais) (logging com redaction de tokens)
- schema.md: — (não toca DB nesta feature; persistência de sessão fica em `40_conversation_session_state`)
- tools.md: — (sem tools nesta feature; orchestrator é bloco 1.4)
- use_cases.md: §1 (setup inicial), §11 (long-polling outbound, zero portas expostas)

---

## Arquivos Envolvidos

**Criar:**

- `polaris/bot/runner.py` — função bloqueante `def run_bot()` e helper síncrono `run_bot_sync()` que constroem o `Application` do `python-telegram-bot` (`ApplicationBuilder().token(...).build()`), registram o handler de fallback e iniciam `application.run_polling(...)`. Inclui o desligamento gracioso (SIGINT/SIGTERM) via mecanismo nativo do PTB. Observação: `Application.run_polling()` é síncrono/bloqueante na PTB v20+
- `polaris/bot/handlers.py` — handler stub `async def handle_message(update, context)` que recebe um `Update` qualquer e responde via `sender.send_message(...)` com mensagem fixa em inglês (`"polaris bot is online (auth gateway pending — feature 08)"`); função `register_handlers(application)` que pluga `MessageHandler(filters.ALL, handle_message)` na `Application`
- `polaris/bot/sender.py` — wrapper assíncrono `async def send_message(bot, chat_id: int, text: str) -> None` que centraliza envio outbound; loga `info` com `chat_id` mas **nunca o token**; eleva qualquer erro do PTB
- `tests/integration/bot/__init__.py`
- `tests/integration/bot/test_runner.py` — integration test que monta o `Application` em modo seco (sem hit real em `api.telegram.org`) e exercita o registro de handlers + handler stub

**Modificar:**

- `polaris/cli/main.py` — substituir o stub `logger.info("polaris run: bot and scheduler will start here in features 07/45")` + `signal.pause()` por chamada a `run_bot_sync()` no comando `run`. Manter o gate `try/except` que converte falha do bot em `typer.Exit(code=1)`. O `run_startup_migrations()` continua como **primeira etapa** dentro do try, e o bot só sobe depois do upgrade de schema completar
- `polaris/bot/__init__.py` — re-exportar `run_bot`, `run_bot_sync` para uso externo (`from polaris.bot import run_bot_sync`)

---

## Critérios de Aceitação

**Configuração e bootstrap**

- [ ] `run_bot()` lê `TELEGRAM_BOT_TOKEN` via `get_settings()` — não acessa `os.environ` diretamente
- [ ] `run_bot()` constrói `Application` via `ApplicationBuilder().token(settings.telegram_bot_token).build()`; nenhuma outra credencial é necessária (long-polling outbound)
- [ ] Em ausência de `TELEGRAM_BOT_TOKEN` no ambiente, `Settings()` levanta `ValidationError` (já garantido pela feature 01) — esta feature **não** adiciona checagem redundante
- [ ] Bot conecta via long-polling — `application.run_polling()` é chamado sem `webhook_url`; nenhuma porta é aberta (`docker run` sem `-p` continua viável)

**Handler stub**

- [ ] `register_handlers(application)` adiciona um único `MessageHandler(filters.ALL, handle_message)` ao `application.handlers` no grupo `0`. Sem `CommandHandler` nesta feature — comandos `/start`/`/help` ficam para feature 17 ou bloco 1.4
- [ ] `handle_message(update, context)` extrai `chat_id = update.effective_chat.id` e chama `sender.send_message(context.bot, chat_id, "polaris bot is online (auth gateway pending — feature 08)")`
- [ ] `handle_message` **não** importa `polaris.llm`, `polaris.conversation`, `polaris.classification` ou qualquer slice DDD — é stub puro de I/O
- [ ] `handle_message` é **resiliente**: se `update.effective_chat` for `None` (ex.: edited message sem chat), loga `warning` e retorna sem levantar; mensagens sem texto (foto, documento, áudio) entram no mesmo handler e recebem a mesma resposta fixa nesta feature

**Wrapper `send_message`**

- [ ] `sender.send_message(bot, chat_id, text)` é uma corotina; chama `await bot.send_message(chat_id=chat_id, text=text)`
- [ ] Loga `logger.info("telegram outbound: chat_id={} len={}", chat_id, len(text))` antes do envio — **nunca** loga o `text` completo (PII), nunca o token
- [ ] Erros do PTB (`telegram.error.TelegramError` e subclasses) propagam — esta camada não captura
- [ ] Wrapper centralizado garante que features futuras (alertas, debate, formatter i18n) tenham um único ponto de saída para outbound

**Integração no `polaris run`**

- [ ] `polaris/cli/main.py::run_command` chama `run_startup_migrations()` (mantido) e, em sucesso, `run_bot_sync()` no lugar de `signal.pause()`
- [ ] `run_bot_sync()` é wrapper síncrono trivial: chama `run_bot()` — vive em `polaris/bot/runner.py` para que a CLI permaneça fina
- [ ] Falha de inicialização do bot (token inválido, erro de DNS) é capturada pelo `try/except` do `run_command` e converte em `typer.Exit(code=1)` (mesmo padrão do auto-migrate)
- [ ] SIGINT (`Ctrl+C`) e SIGTERM (encerramento do container) param o bot de forma limpa: `application.run_polling()` da PTB já trata sinais nativamente — esta feature **não** sobrepõe esse comportamento. Logar `logger.info("polaris bot shutdown complete")` no fim de `run_bot()`

**Long-polling outbound — verificação por configuração**

- [ ] `application.run_polling()` é chamado **sem** `webhook_url`, **sem** `listen`, **sem** `port`, **sem** `url_path` — qualquer um desses argumentos torna o bot servidor inbound, contrariando [§7.5.5](../../prd.md#755-telegram-via-long-polling)
- [ ] `Dockerfile` da feature 02 já não expõe portas (`EXPOSE`) e `docker-compose.yml` não mapeia `-p` — esta feature **não** acrescenta nada nessa linha; apenas confia no contrato

**Logging e redaction**

- [ ] Logs do bot vão pelo `loguru` configurado pela feature 05 — sem `print()`, sem `logging` da stdlib, sem chamada direta ao logger interno do PTB
- [ ] O **token do Telegram** nunca aparece em log: a função `redact_secrets` da feature 05 já cobre o pattern de token Bot API; verificar com asserção de teste que uma string artificial contendo o token é redactada antes de sair pro sink
- [ ] `chat_id` pode aparecer em log (não é segredo); conteúdo da mensagem do usuário **não** vai pra log nesta feature

**Tests**

- [ ] `tests/integration/bot/test_runner.py::test_application_builder_uses_token_from_settings` — monkeypatch `TELEGRAM_BOT_TOKEN=fake-token-123`; chama o builder helper; assertir que `application.bot.token == "fake-token-123"`
- [ ] `test_register_handlers_adds_single_message_handler` — instancia uma `Application` sem rodar polling; chama `register_handlers(app)`; assertir que `app.handlers[0]` contém **um único** `MessageHandler` cobrindo `filters.ALL`
- [ ] `test_handle_message_sends_fixed_reply` — fabricar `Update` simulado com `effective_chat.id = 123` e mensagem de texto; mockar `context.bot.send_message` (via `pytest-mock`); chamar `handle_message(update, context)`; assertir que `context.bot.send_message` foi chamado com `chat_id=123` e text contendo `"polaris bot is online"`
- [ ] `test_handle_message_no_chat_logs_warning_and_returns` — fabricar `Update` sem `effective_chat`; chamar handler; assertir que `context.bot.send_message` **não** foi chamado e que o log de `WARNING` foi emitido
- [ ] `test_send_message_does_not_log_text_body` — chamar `send_message(bot_mock, 42, "secret payload here")` com captura de log; assertir que a string `"secret payload here"` **não** aparece em nenhuma linha capturada e que `len=...` aparece com o valor correto
- [ ] `test_run_polling_called_without_webhook_args` — mockar `Application.run_polling` para retornar imediatamente; chamar `run_bot()`; assertir que `run_polling` foi chamado **sem** `webhook_url`/`listen`/`port`/`url_path` nos kwargs
- [ ] `test_token_redacted_in_logs` — emitir uma linha de log artificial no formato `"calling https://api.telegram.org/bot{token}/getUpdates"` com token de 46 chars (formato válido); capturar via sink em memória; assertir que o token não aparece (foi redactado)
- [ ] `pytest tests/integration/bot` passa
- [ ] LLM **não** é chamado nesta feature — `respx` em modo strict (configurado pelo bloco de testes) garante que nenhuma rota outbound de LLM é tocada; rotas pra `api.telegram.org` são mockadas via mocks do `python-telegram-bot` (`telegram.Bot` mock), não via `respx`

**CLI smoke**

- [ ] `polaris run --help` continua imprimindo help sem erro
- [ ] Em ambiente com `.env` real (token + IDs), `polaris run` sobe o auto-migrate e em seguida o bot; o usuário pode mandar mensagem ao bot e receber a resposta fixa `"polaris bot is online ..."`. **Sem checagem de autorização** ainda — esse é o trabalho da feature 08
- [ ] `Ctrl+C` no terminal encerra o bot com mensagem `polaris bot shutdown complete` no log e exit code `0`

---

## Fora do Escopo

- **Validação de `telegram_user_id` autorizado** — feature [`08_auth_gateway_bootstrap`](../08_auth_gateway_bootstrap/spec.md). Esta feature 07 deixa o bot aberto a qualquer chat — é a próxima feature que adiciona o gateway.
- **Modo bootstrap (`AUTHORIZED_TELEGRAM_IDS=` vazio loga ID)** — feature 08 também.
- **Roteamento para o LLM orquestrador** — bloco 1.4 (`33_tool_loader_dispatcher`, `40_conversation_session_state` etc.). O handler stub aqui não chama LLM.
- **Handler de áudio (`voice`/`audio`)** — feature [`44_telegram_voice_handler`](../../state.md). O `MessageHandler(filters.ALL, ...)` desta feature *aceita* mensagens de áudio mas só responde com a string fixa.
- **Tratamento de comandos (`/start`, `/help`)** — coberto parcialmente pelo README de feature 17 e expandido pelo bloco 1.4. Esta feature não registra `CommandHandler`.
- **Formatter i18n / tradução de mensagens** — feature [`42_i18n_locale`](../../state.md). A string fixa do stub é **hardcoded em inglês** (mensagem técnica, não user-facing real).
- **Persistência da `conversation_session`** — feature [`40_conversation_session_state`](../../state.md). O handler aqui é stateless.
- **Webhook como alternativa ao long-polling** — explicitamente fora do MVP por [§7.5.5](../../prd.md#755-telegram-via-long-polling).
- **Scheduler (jobs 08h/20h, cleanup, fechamento de fatura)** — feature [`45_alerts_scheduler`](../../state.md) e descendentes do bloco 1.6. O `polaris run` desta feature liga **só o bot**; o scheduler é cabeado depois sem alterar a estrutura criada aqui.
- **Métricas de saúde (uptime, contador de mensagens, latência outbound)** — fora do MVP. `polaris stats` ([`67_cli_stats`](../../state.md)) cobre LLM, não bot.
