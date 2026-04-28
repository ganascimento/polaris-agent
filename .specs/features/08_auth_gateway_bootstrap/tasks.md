# Tasks — Feature 08: auth_gateway_bootstrap

## Antes de Começar

Leia antes de escrever qualquer linha:

- `.specs/features/08_auth_gateway_bootstrap/spec.md` — esta feature
- `CLAUDE.md` — gateway é parte do controller (não cria service); `polaris/bot/` agrega Telegram I/O completo (handlers + gateway + sender)
- `.specs/prd.md` [§7.5.3 Controle de acesso em runtime](../../prd.md#753-controle-de-acesso-em-runtime) — fonte primária; copiar **literalmente** o formato da mensagem de bootstrap
- `.specs/prd.md` [§7.5.8 Modelo de segurança](../../prd.md#758-modelo-de-segurança) — zero token para outsider, sem revelar bot
- `.specs/features/07_telegram_long_polling/spec.md` — entender `handlers.handle_message` que será modificado
- `polaris/config/settings.py` (feature 01) — `Settings.authorized_telegram_ids: list[int]` já é parseado de CSV (`""` → `[]`)
- `polaris/bot/handlers.py` (feature 07) — função `handle_message` que recebe a injeção do gateway
- `.specs/state.md` — confirma deps `07`

Não ler:

- Specs de bloco 1.4 ou debate — gateway é independente de roteamento de tools.
- Spec de feature 15 (CLI `users`) — a CLI virá depois e adiciona persistência em DB; nesta feature a fonte de IDs é só env.

---

## Plano de Execução

TDD aplica — função pura `is_authorized` + função integradora `authorize_or_log` têm comportamento determinístico, branches claros e impacto direto em UX (silêncio vs. log). Dois grupos sequenciais.

- **Grupo 1 — testes** (sequencial, **pausa para aprovação**): `tests/integration/bot/test_gateway.py` + ajustes em `tests/integration/bot/test_runner.py` para cobrir os novos casos do handler.
- **Grupo 2 — implementação** (após aprovação): `polaris/bot/gateway.py` + edição de `polaris/bot/handlers.py` + re-export em `polaris/bot/__init__.py`.

Sem paralelismo — escopo coeso.

---

### Grupo 1 — Testes (um agente)

**Tarefa:** escrever `tests/integration/bot/test_gateway.py` cobrindo a matriz do spec, e estender `tests/integration/bot/test_runner.py` com os 3 cenários novos do handler (outsider → silêncio, bootstrap → silêncio + log, autorizado → resposta).

1. Imports em `test_gateway.py`:
   ```python
   from unittest.mock import AsyncMock, MagicMock

   import pytest
   from telegram import Update, User, Chat, Message

   from polaris.bot import gateway, handlers
   from polaris.config import get_settings
   ```

2. Fixture local em `test_gateway.py` (ou em conftest do diretório) que limpa `get_settings` cache:
   ```python
   @pytest.fixture(autouse=True)
   def _reset_settings_cache():
       get_settings.cache_clear()
       yield
       get_settings.cache_clear()
   ```

3. Casos a cobrir (cada um numerado pelo critério do spec):

   - `test_is_authorized_empty_list_blocks_all` — `gateway.is_authorized(123, []) is False`; também `gateway.is_authorized(0, []) is False`.
   - `test_is_authorized_in_list_returns_true` — `gateway.is_authorized(123, [123, 456]) is True`.
   - `test_is_authorized_not_in_list_returns_false` — `gateway.is_authorized(789, [123, 456]) is False`.
   - `test_authorize_or_log_bootstrap_logs_id_and_returns_false` — `monkeypatch.setenv("AUTHORIZED_TELEGRAM_IDS", "")`; sink de log em memória; construir `Update` com `effective_user = User(id=42, ...)`; `assert gateway.authorize_or_log(update) is False`; assertir 1 linha de log nível `INFO` contendo a string exata `"[BOOTSTRAP]"`, `"telegram_user_id=42"` e `"AUTHORIZED_TELEGRAM_IDS"`.
   - `test_authorize_or_log_authorized_returns_true_no_log` — `setenv("AUTHORIZED_TELEGRAM_IDS", "100,200")`; user 100; sink captura logs; `gateway.authorize_or_log(update) is True`; assertir **nenhuma** linha emitida pelo gateway nesse fluxo.
   - `test_authorize_or_log_unauthorized_returns_false_warns` — `setenv("AUTHORIZED_TELEGRAM_IDS", "100,200")`; user 999; assertir `False` e log `WARNING` contendo `"unauthorized"` e `"999"`.
   - `test_authorize_or_log_no_effective_user_returns_false_silently` — `Update` com `effective_user = None`; assertir `False` e nenhum log emitido pelo gateway.
   - `test_authorize_or_log_uses_settings_not_env_directly` — patchar `polaris.bot.gateway.get_settings` para retornar Mock com `authorized_telegram_ids=[7]`; user 7 → True. Garante que a função respeita a camada Settings (não lê `os.environ`).

4. Em `test_runner.py` (já existente da feature 07), adicionar:

   - `test_handle_message_outsider_skips_send` — `setenv("AUTHORIZED_TELEGRAM_IDS", "100")`; user 999; mock `context.bot.send_message`; `await handlers.handle_message(update, context)`; assertir zero chamadas a `send_message`.
   - `test_handle_message_bootstrap_skips_send_but_logs` — lista vazia; user 555; mock `send_message`; sink log; assertir `send_message` zero, log `[BOOTSTRAP]` 1.
   - `test_handle_message_authorized_sends_authorized_reply` — lista `[42]`; user 42; mock send; `await` handler; assertir `send_message` chamado 1× com texto contendo `"polaris bot is online and authorized"` (substring exata — o disclaimer "feature 08 pending" foi removido).
   - `test_handle_message_outsider_does_not_touch_llm` — patchar `polaris.llm` (módulo inteiro) para `MagicMock`; outsider; handler; assertir zero acessos via `mock_calls`. (Mesmo que `polaris.llm` ainda seja stub vazio, o teste é guard pra futuro cabeamento.)

5. **Ajustar** o teste `test_handle_message_sends_fixed_reply` da feature 07 para refletir a nova string `"polaris bot is online and authorized"` (era `"polaris bot is online (auth gateway pending — feature 08)"`). Razão: agora o gateway existe, o disclaimer sai. Atualizar o assert.

6. Convenções dos testes:
   - Usar `monkeypatch.setenv` + `get_settings.cache_clear()` (fixture autouse já cobre).
   - **Não** chamar `api.telegram.org` real; `Bot` é sempre mock.
   - Helper local `_make_update(user_id: int | None) -> Update` para reduzir boilerplate de construção de `Update`/`User`/`Message`/`Chat`.
   - Sink loguru em memória via `logger.add(io.StringIO, format="{level}|{message}")` removido no teardown.

7. **Parar após criar/ajustar testes.** Aguardar aprovação do usuário antes de implementar.

---

### Grupo 2 — Implementação (um agente, após aprovação)

**Tarefa:** implementar `polaris/bot/gateway.py`, modificar `polaris/bot/handlers.py` e re-export em `polaris/bot/__init__.py` até todos os testes passarem.

1. Criar `polaris/bot/gateway.py`:
   ```python
   from loguru import logger
   from telegram import Update

   from polaris.config import get_settings


   def is_authorized(telegram_user_id: int, authorized_ids: list[int]) -> bool:
       if not authorized_ids:
           return False
       return telegram_user_id in authorized_ids


   def authorize_or_log(update: Update) -> bool:
       user = update.effective_user
       if user is None:
           return False

       settings = get_settings()
       authorized = settings.authorized_telegram_ids

       if not authorized:
           logger.info(
               "[BOOTSTRAP] mensagem recebida de telegram_user_id={} — adicione esse ID em "
               "AUTHORIZED_TELEGRAM_IDS pra autorizar",
               user.id,
           )
           return False

       if user.id in authorized:
           return True

       logger.warning("unauthorized telegram_user_id={} ignored", user.id)
       return False
   ```
   - Função pura `is_authorized` continua testável sem `Settings`.
   - `authorize_or_log` é síncrona — não toca rede.

2. Modificar `polaris/bot/handlers.py`:
   ```python
   from loguru import logger
   from telegram import Update
   from telegram.ext import Application, ContextTypes, MessageHandler, filters

   from polaris.bot.gateway import authorize_or_log
   from polaris.bot.sender import send_message

   _AUTHORIZED_REPLY = "polaris bot is online and authorized"


   async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
       chat = update.effective_chat
       if chat is None:
           logger.warning("telegram inbound without effective_chat: update_id={}", update.update_id)
           return
       if not authorize_or_log(update):
           return
       await send_message(context.bot, chat.id, _AUTHORIZED_REPLY)


   def register_handlers(application: Application) -> None:
       application.add_handler(MessageHandler(filters.ALL, handle_message))
   ```
   - Constante `_STUB_REPLY` é renomeada para `_AUTHORIZED_REPLY` e o conteúdo atualizado (sem o disclaimer "feature 08 pending").

3. Atualizar `polaris/bot/__init__.py`:
   ```python
   from polaris.bot.gateway import authorize_or_log, is_authorized
   from polaris.bot.runner import run_bot, run_bot_sync

   __all__ = ["authorize_or_log", "is_authorized", "run_bot", "run_bot_sync"]
   ```

4. Validar:
   - `pytest tests/integration/bot -v` — todos os testes (runner.py atualizado + gateway.py novo) passam.
   - `pytest` — suíte completa continua passando.
   - `ruff check polaris tests` — limpo.
   - Smoke manual com `.env` real:
     - Bootstrap: `AUTHORIZED_TELEGRAM_IDS=` (vazio) → mensagem ao bot → bot silente, `polaris logs tail` mostra `[BOOTSTRAP] ... id=...`.
     - Autorizado: `AUTHORIZED_TELEGRAM_IDS=<seu_id>` → restart → mensagem → reply `"polaris bot is online and authorized"`.
     - Outsider: outro device → silêncio + log `WARNING unauthorized id=...`.

**Convenções obrigatórias:**

- Código em inglês (variáveis, funções, módulos).
- Mensagem do `[BOOTSTRAP]` é uma **mensagem técnica** (sai em log, em inglês com a parte canônica em pt-BR conforme PRD §7.5.3 — manter literal o que está no PRD para preservar a regra "mensagens de log em inglês"; **exceção**: a substring em pt-BR `"adicione esse ID em ... pra autorizar"` vem do PRD §7.5.3, que é o contrato para a UX do bootstrap, e fica intocada).
- `loguru` para todo log; sem `print`, sem `logging` stdlib.
- Sem comentários explicando o óbvio. Se houver dúvida sobre por que a função é síncrona apesar do contexto async (handler), inline no docstring de `authorize_or_log` cabe **uma linha** ("Sync: gateway is in-process; never touches network.").
- **Não** introduzir camada `Service` aqui — gateway é parte do controller boundary, alinhado com CLAUDE.md.
- **Não** persistir nada no DB — `Settings.authorized_telegram_ids` é a fonte; persistência DB chega na feature 15.

---

## Condição de Conclusão

- Todos os critérios de aceitação do `spec.md` satisfeitos.
- `pytest tests/integration/bot` passa (runner.py + gateway.py).
- `ruff check polaris tests` passa.
- Smoke manual confirma os 3 caminhos: bootstrap, autorizado, outsider.
- Atualizar `.specs/state.md`: setar `08_auth_gateway_bootstrap` para `concluida`.
- Registrar em `.specs/notes.md` (seção "Decisões de Implementação"):
  - A precedência de fonte de IDs autorizados nesta fase é env-only. Quando feature 15 entregar `polaris users add/remove/list`, a leitura passa a consultar tabela primeiro e cair pra env como fallback (alinhado com §7.5.6.7). O ponto onde isso entra é `gateway.authorize_or_log` (uma única função pra refatorar).
  - Mensagem do bootstrap usa fragmento em pt-BR vindo literal do PRD §7.5.3 — exceção justificada à regra "logs em inglês"; futuras alterações pra inglês exigem revisão do PRD.
