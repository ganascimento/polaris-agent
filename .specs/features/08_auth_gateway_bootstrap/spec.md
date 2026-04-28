# Feature 08 — auth_gateway_bootstrap

## Objetivo

Plugar um **gateway de autorização** entre o handler de mensagem do Telegram (long-polling) e qualquer processamento real: toda mensagem recebida pelo bot é checada contra a lista `AUTHORIZED_TELEGRAM_IDS` antes de qualquer custo (LLM, DB, processamento). IDs não autorizados são **descartados silenciosamente no chat** (sem custo de token e sem revelar a existência do bot a outsiders) e registrados em log técnico — comportamento canônico de [§7.5.3](../../prd.md#753-controle-de-acesso-em-runtime).

A feature também entrega o **modo bootstrap**: quando `AUTHORIZED_TELEGRAM_IDS` está vazio, o gateway **não autoriza ninguém** mas loga o `telegram_user_id` de cada mensagem em nível `INFO` com prefixo `[BOOTSTRAP]`. Esse mecanismo dá ao usuário um caminho self-contained pra descobrir o próprio ID no primeiro setup, sem depender de `@userinfobot` ou similar:

1. Sobe o container com `AUTHORIZED_TELEGRAM_IDS=` vazio.
2. Manda qualquer mensagem ao bot pelo Telegram.
3. Lê o log (`docker logs polaris-agent` ou `polaris logs tail`) e copia o ID.
4. Atualiza a env e dá restart no container (ou usa `polaris users add <id>` quando feature [`15_cli_users`](../15_cli_users/spec.md) entregar persistência em DB).

Sem esta feature, o bot da feature 07 fica aberto a qualquer chat. Com ela, o sistema fica **fechado por default** — outsiders não consomem token, e o setup permanece self-contained.

---

## Referência nos Specs

- CLAUDE.md: "Estrutura de pastas desejada" — `polaris/bot/` agrupa Telegram I/O incluindo `gateway`; "Camadas — controller / service / domain / repository" — gateway é parte do controller (filtro pré-handler), não cria service novo; "Modo bootstrap" no Glossário curto
- prd.md: [§7.5.3 Controle de acesso em runtime](../../prd.md#753-controle-de-acesso-em-runtime) (fonte primária — define o gateway e o modo bootstrap), [§7.5.8 Modelo de segurança](../../prd.md#758-modelo-de-segurança) (zero custo de token para outsiders), [§8 Requisitos não-funcionais](../../prd.md#8-requisitos-não-funcionais) (performance: rejeição antes de qualquer LLM)
- schema.md: — (sem persistência; fonte de autorização nesta feature é `Settings.authorized_telegram_ids` da feature 01; a CLI `users add/remove/list` da feature 15 vai cabear DB depois — esta feature não toca lá)
- tools.md: —
- use_cases.md: §1 (descobrir `telegram_user_id` via modo bootstrap), §11 (gateway rejeita outsider sem custo de token)

---

## Arquivos Envolvidos

**Criar:**

- `polaris/bot/gateway.py` — função pura `is_authorized(telegram_user_id: int, authorized_ids: list[int]) -> bool` (testável sem `Settings`); função `authorize_or_log(update: Update) -> bool` que aplica a regra do PRD §7.5.3 (lista vazia → log `[BOOTSTRAP] ... id=...` e retorna `False`; ID na lista → `True`; ID fora → `False` silencioso)
- `tests/integration/bot/test_gateway.py` — integration test cobrindo lista vazia (bootstrap), ID autorizado, ID não autorizado, update sem `from_user`, idempotência (mesma mensagem repetida não muda comportamento)

**Modificar:**

- `polaris/bot/handlers.py` — `handle_message` chama `authorize_or_log(update)` **antes** de qualquer `send_message`. Se retornar `False`, retorna sem enviar resposta (silencioso no chat). O log técnico de outsider (`WARNING`) e bootstrap (`INFO`) fica em `gateway.py`
- `polaris/bot/__init__.py` — re-exportar `is_authorized` e `authorize_or_log` para uso pelo bloco 1.4 e features futuras

---

## Critérios de Aceitação

**Função pura `is_authorized`**

- [ ] Assinatura: `def is_authorized(telegram_user_id: int, authorized_ids: list[int]) -> bool`
- [ ] `authorized_ids = []` → retorna `False` para qualquer `telegram_user_id` (bootstrap mode bloqueia)
- [ ] `telegram_user_id in authorized_ids` → retorna `True`
- [ ] `telegram_user_id not in authorized_ids` → retorna `False`
- [ ] Função é **pura** — sem leitura de `Settings`, sem log, sem efeito colateral. Testável isoladamente

**Função integradora `authorize_or_log`**

- [ ] Assinatura: `def authorize_or_log(update: Update) -> bool` (síncrona — não toca rede)
- [ ] Lê `Settings.authorized_telegram_ids` via `get_settings()` (cacheado por `lru_cache`)
- [ ] Extrai `from_user.id` do `Update`. Se `update.effective_user` é `None` (caso raro — ex.: certos channel posts), retorna `False` silenciosamente sem log
- [ ] Lista vazia (modo bootstrap): emite **um único** log `INFO` com formato exato:
  ```
  [BOOTSTRAP] mensagem recebida de telegram_user_id={id} — adicione esse ID em AUTHORIZED_TELEGRAM_IDS pra autorizar
  ```
  e retorna `False`. **Sem** resposta ao usuário (quem mandou descobre via leitura de log do container, conforme [§7.5.3](../../prd.md#753-controle-de-acesso-em-runtime))
- [ ] Lista preenchida + ID autorizado: retorna `True`, **sem log de autorização** (evita ruído em mensagens normais; logs por mensagem são responsabilidade dos handlers)
- [ ] Lista preenchida + ID não autorizado: retorna `False`, emite log `WARNING` `unauthorized telegram_user_id={id} ignored` (1 linha, sem PII além do ID — que é público no Telegram)
- [ ] **Não** envia mensagem ao usuário não autorizado (zero token, sem revelar existência do bot — alinhado com §7.5.8)

**Integração no handler stub da feature 07**

- [ ] `polaris/bot/handlers.py::handle_message` chama `authorize_or_log(update)` como **primeira ação** após o early-return de `effective_chat is None`
- [ ] Se `authorize_or_log` retorna `False`, `handle_message` retorna sem enviar resposta — comportamento idêntico para outsider e bootstrap
- [ ] Se retorna `True`, `handle_message` continua e envia a string stub `"polaris bot is online (auth gateway pending — feature 08)"`. **Atualizar** essa string para `"polaris bot is online and authorized"` (ou similar) — agora que o gateway existe, o disclaimer "feature 08 pending" sai. Manter em inglês

**Performance e segurança**

- [ ] Gateway é **síncrono** e **não toca rede** — rejeitar outsider custa ~µs (lookup em lista pequena)
- [ ] Nenhuma chamada LLM ou consulta DB acontece para mensagens não autorizadas — verificável por integration test que mocka `polaris.llm` e `polaris.db.get_session` e assertir zero invocações no caminho de rejeição
- [ ] Token do bot **não** é exposto em log de bootstrap; só `telegram_user_id` (que é público no Telegram)

**Tests**

- [ ] `tests/integration/bot/test_gateway.py::test_is_authorized_empty_list_blocks_all` — `is_authorized(123, []) is False`; idem para outros IDs
- [ ] `test_is_authorized_in_list_returns_true` — `is_authorized(123, [123, 456]) is True`
- [ ] `test_is_authorized_not_in_list_returns_false` — `is_authorized(789, [123, 456]) is False`
- [ ] `test_authorize_or_log_bootstrap_logs_id` — `monkeypatch.setenv("AUTHORIZED_TELEGRAM_IDS", "")`, `get_settings.cache_clear()`; `Update` com `effective_user.id = 42`; capturar log; assertir nível `INFO` e mensagem contém `"[BOOTSTRAP]"` e `"42"`; `authorize_or_log(update) is False`
- [ ] `test_authorize_or_log_authorized_returns_true_no_log` — `setenv("AUTHORIZED_TELEGRAM_IDS", "100,200")`; `Update` com `effective_user.id = 100`; assertir `authorize_or_log(update) is True` e nenhum log de auth emitido
- [ ] `test_authorize_or_log_unauthorized_warns` — `setenv("AUTHORIZED_TELEGRAM_IDS", "100,200")`; `Update` com `effective_user.id = 999`; assertir `False` e log `WARNING` com `"unauthorized"` e `"999"`
- [ ] `test_authorize_or_log_no_user_returns_false_silently` — `Update` sem `effective_user` (channel post simulado); assertir `False` e **nenhum** log emitido (silencioso)
- [ ] `test_handle_message_outsider_skips_send` — `setenv` lista com `[100]`; `Update` user=`999`; `context.bot.send_message = AsyncMock()`; `await handle_message(update, context)`; assertir que `send_message` **não** foi chamado
- [ ] `test_handle_message_bootstrap_skips_send_but_logs` — `setenv("AUTHORIZED_TELEGRAM_IDS", "")`; `Update` user=`555`; assertir `send_message` não chamado e log `[BOOTSTRAP]` presente
- [ ] `test_handle_message_authorized_sends_reply` — lista `[42]`; `Update` user=`42`; assertir `send_message` chamado com texto contendo `"polaris bot is online and authorized"`
- [ ] `test_handle_message_does_not_call_llm` — patchar `polaris.llm` para `MagicMock` que registra chamadas; outsider `Update`; `handle_message`; assertir zero invocações em qualquer atributo do mock
- [ ] `pytest tests/integration/bot` (incluindo `test_runner.py` da feature 07 + `test_gateway.py` desta) passa
- [ ] `ruff check polaris tests` passa

**Smoke manual**

- [ ] Container subido com `AUTHORIZED_TELEGRAM_IDS=` (vazio) — usuário manda mensagem ao bot → bot **não responde**, mas `polaris logs tail` mostra `[BOOTSTRAP] mensagem recebida de telegram_user_id=...`
- [ ] Após preencher `AUTHORIZED_TELEGRAM_IDS=<id>` no `.env` e restart — bot responde normalmente com `"polaris bot is online and authorized"`
- [ ] Outro device (não autorizado) manda mensagem → silêncio total no chat; log `WARNING unauthorized` aparece

---

## Fora do Escopo

- **CLI `polaris users add/remove/list`** — feature [`15_cli_users`](../15_cli_users/spec.md). Esta feature 08 lê apenas `Settings.authorized_telegram_ids` (fonte env). A camada DB com precedência sobre env vem na feature 15.
- **Resposta amigável ao outsider** ("este é um bot privado") — fora do MVP. [§7.5.3](../../prd.md#753-controle-de-acesso-em-runtime) menciona "ou respondida com mensagem fixa" como **opcional**; o default escolhido pelo PRD é silêncio. Reverter essa decisão é alteração de produto, não desta feature.
- **Rate-limiting de outsider que tenta repetidamente** — fora do MVP. Telegram já aplica algumas proteções; resposta silenciosa é dissuasor suficiente.
- **Anti-replay / autenticação de canal** — fora do MVP. `telegram_user_id` é confiável o suficiente; fortalecer pertence a um threat model além do single-user (§7.5.7).
- **Persistência do log de bootstrap em DB** — fora do MVP. Log em `loguru` é a interface oficial.
- **Notificação ao admin quando outsider tenta** — fora do MVP. `WARNING` em log é suficiente; um job de alerta pra "outsiders nas últimas 24h" não está no catálogo de §5.4.2.
- **Integração com Telegram Login Widget / passwords** — irrelevante; o canal de I/O é o próprio bot, autenticado via `telegram_user_id`.
