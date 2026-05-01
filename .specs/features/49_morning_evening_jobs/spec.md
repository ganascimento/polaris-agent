# Feature 49 — morning_evening_jobs

## Objetivo

Registrar os **3 jobs cron determinísticos** do scheduler ([PRD §5.4.1](../../prd.md#541-arquitetura-baseada-em-jobs-agendados)) que produzem alertas proativos: o job das **08h** (contas do dia, projeção do mês), o job das **20h** (consolidação, padrões, transações do dia), e o registro do cron diário do **`monthly_materialization`** (já implementado pela feature 27, falta só decorar com `@scheduled`). Cada job orquestra: `AlertCatalogService.evaluate(today)` → `AlertFormatterService.format(triggers, locale=...)` → `bot.send_message(chat_id, text)` → `AlertHistoryRepository.persist(triggers, notified_at=now)` (este último delegado à feature 52). Esta feature **não** implementa as regras (47), o formatter (48), nem o dedup/history (52) — só **monta e registra os jobs**, conectando as peças em ordem correta com `try/finally` + UoW por execução.

Destrava: junto com 47, 48, 52, fecha o ciclo proativo de alertas (use_cases.md §7).

---

## Referência nos Specs

- prd.md: §5.4.1 (jobs 08h/20h/cleanup), §9.5 (Job proativo das 08h — passos 1-6)
- prd.md: §5.1.2 (Materialização mensal, dia 1, idempotente)
- schema.md: `alert_history` (consumido via repository da feature 52); `authorized_user` (resolver chat_id alvo do envio)
- tools.md: nenhuma tool implementada
- use_cases.md: §7 (Job das 08h, Job das 20h, materialização mensal)

---

## Arquivos Envolvidos

**Criar:**

- `polaris/scheduler/jobs/__init__.py` (modificar/criar) — re-exporta os 3 jobs e **importa-os para popular `_REGISTERED_JOBS`** via `@scheduled`.
- `polaris/scheduler/jobs/morning_alerts.py` — `@scheduled(cron="0 8 * * *") def run_morning_alerts() -> None`.
- `polaris/scheduler/jobs/evening_alerts.py` — `@scheduled(cron="0 20 * * *") def run_evening_alerts() -> None`.
- `polaris/alerts/domain/services/dispatcher.py` — `AlertDispatcher.run(now: datetime, *, header: Literal["morning","evening","generic"]) -> AlertDispatchResult`. Lógica orquestradora compartilhada pelos 2 jobs (08h e 20h). Recebe `Session` + `Bot` por construtor; chama `evaluate` → `persist_pending` → `format` → `send` → `mark_notified`.
- `tests/integration/scheduler/test_morning_evening_jobs.py` — testes de integração com `BackgroundScheduler` real, alertas mockados, Telegram mockado.
- `tests/integration/alerts/test_dispatcher.py` — testes da `AlertDispatcher` com integration_db_session + mocks de formatter e bot.

**Modificar:**

- `polaris/scheduler/jobs/monthly_materialization.py` — adicionar `@scheduled(cron="0 1 1 * *")` ao `run_monthly_materialization` (importa `from polaris.scheduler import scheduled`).
- `polaris/scheduler/__init__.py` — após o re-export atual, garantir que `polaris.scheduler.jobs` é importado em `start()` (ou logo depois de `from polaris.scheduler.runner import ...`) para que o decorator dispare em tempo de import. **Decisão de implementação:** importar `polaris.scheduler.jobs` dentro de `start()` (lazy) — preserva `polaris --version` em ambientes sem env de DB.

---

## Critérios de Aceitação

**Registro dos jobs:**

- [ ] `import polaris.scheduler.jobs` popula `polaris.scheduler.registry._REGISTERED_JOBS` com **exatamente 3 entradas**: `("0 8 * * *", run_morning_alerts)`, `("0 20 * * *", run_evening_alerts)`, `("0 1 1 * *", run_monthly_materialization)`.
- [ ] Reimportar o pacote (re-exec do `__init__.py`) **não duplica** entradas — protegido pelo dedup do `@scheduled` por `module.name` (feature 45).
- [ ] `polaris.scheduler.start()` chamado após o import registra os 3 jobs no `BackgroundScheduler` com `id == module.name`.
- [ ] Cron expressions: `"0 8 * * *"` (08h00 todos os dias), `"0 20 * * *"` (20h00 todos os dias), `"0 1 1 * *"` (01h00 do dia 1 de cada mês). TZ vem de `Settings.timezone` (feature 45 já consome).

**Job das 08h e 20h:**

- [ ] `run_morning_alerts()` e `run_evening_alerts()` são **stateless wrappers**:
  - Abrem `Session` via `_engine_module.get_session()`.
  - Constroem `AlertDispatcher(session, bot=_get_bot_lazy())`.
  - Chamam `dispatcher.run(now=datetime.now(UTC), header="morning"|"evening")`.
  - `try/except`: erro propagado é logado (`logger.exception`) e **não levanta** — APScheduler logaria de novo, e queremos que falha numa execução não derrube o scheduler.
  - `try/finally`: `session.commit()` no fim do try; `session.rollback()` no except.
- [ ] **Resolução do `chat_id`:** o sistema é single-user. O dispatcher resolve via `AuthorizedUserRepository.list_all()` — primeira linha (ou `Settings.authorized_telegram_ids[0]` em modo bootstrap). Se não houver usuário autorizado, log `WARNING "alerts: no authorized user; skipping send"` e segue sem erro (jobs continuam evaluating + persisting; apenas o send é skipped, e dedup via feature 52 evitará re-disparo eterno na próxima janela).

**`AlertDispatcher.run`:**

- [ ] Pipeline:
  1. `triggers = AlertCatalogService(session).evaluate(today=now.date())`.
  2. `if not triggers: log INFO "alerts: nothing to send"; return AlertDispatchResult(triggers=[], sent=False)`.
  3. **Filtro pré-formatter (dedup com `alert_history`):** delegado à feature 52 via `AlertHistoryRepository.filter_new(triggers)` — retorna apenas triggers cujo `(alert_id, dedup_key)` ainda não foi notificado em janela de N dias. Esta feature 49 só **chama** o filtro; a regra de dedup é responsabilidade da 52. Quando a 52 ainda não estiver pronta, esta feature usa um stub `_filter_new_passthrough(triggers) -> triggers` claramente marcado como `# TODO(feature 52)`.
  4. `locale = LocaleService.get(session).code` (consumir locale ativo; existe em `polaris/i18n/`).
  5. `message = AlertFormatterService(session).format(new_triggers, locale=locale, header=header)`.
  6. `if not message: log INFO; return`.
  7. `chat_id = self._resolve_chat_id()`. `if chat_id is None: log WARNING; persist_only(triggers); return`.
  8. `await bot.send_message(chat_id, message)` — chamado de dentro de `asyncio.run(...)` ou via helper sync (jobs APScheduler rodam em thread; `python-telegram-bot` Bot é async).
  9. `AlertHistoryRepository.persist_with_notified_at(new_triggers, notified_at=now)` — feature 52 implementa.
  10. `return AlertDispatchResult(triggers=new_triggers, sent=True)`.

- [ ] Falha em `send_message` (`telegram.error.TelegramError`) → log `ERROR`; **persiste** o `alert_history` mas com `notified_at=NULL` (feature 52 grava sem o timestamp); próxima janela tenta de novo (dedup permite quando `notified_at IS NULL`).
- [ ] Job nunca chama LLM diretamente — só via `AlertFormatterService` (que já faz fallback determinístico em caso de falha).

**Materialização mensal:**

- [ ] `monthly_materialization.run_monthly_materialization` ganha `@scheduled(cron="0 1 1 * *")` mas **mantém** sua assinatura `(*, today: date | None = None)` — o decorator preserva via `functools.wraps`. Cron chama sem args (today default).
- [ ] Idempotência (feature 27 já garante) preservada: re-chamar no mesmo mês não duplica.
- [ ] Falha do `materialize_month` (rollback) é logada e propagada — APScheduler captura.

**Observabilidade:**

- [ ] `INFO`: `"alerts.morning fired triggers={N} new={M} sent={true|false}"` (sem conteúdo).
- [ ] `INFO`: `"alerts.evening fired ..."`.
- [ ] `INFO`: `"monthly_materialization fired reference_month={YYYY-MM}"` (já existe na feature 27 — só conferir que o decorator não silenciou).
- [ ] Logs em inglês; sem PII; sem payload de alerta.

**Testes:**

- [ ] `test_morning_evening_jobs.py`:
  - `test_jobs_registered`: import `polaris.scheduler.jobs`; afirma `_REGISTERED_JOBS` contém os 3 esperados com cron corretos. Afirma `module.name` único (sem duplicata).
  - `test_morning_runs_dispatcher`: monkeypatch `AlertDispatcher.run` → asserir chamada com `header="morning"`.
  - `test_evening_runs_dispatcher`: idem com `header="evening"`.
  - `test_monthly_materialization_decorated`: chamada direta `run_monthly_materialization(today=date(2026,5,1))` ainda funciona (decorator transparente).
  - `test_jobs_registered_via_scheduler_start`: chamar `polaris.scheduler.start()` com `monkeypatch` da TZ; afirma `runner._SCHEDULER.get_jobs()` contém os 3 ids esperados; chamar `shutdown()`.
- [ ] `test_dispatcher.py`:
  - `test_run_no_triggers_returns_early`: stub catalog retorna `[]`; afirma format/send não chamados.
  - `test_run_filters_via_history`: stub `filter_new` retorna subset; format/send chamados só com subset.
  - `test_run_sends_to_resolved_chat_id`: insere 2 `authorized_user` no DB; afirma envio para o primeiro.
  - `test_run_skips_send_when_no_authorized`: zero authorized; assert `WARNING "no authorized user"`; persiste history mesmo assim.
  - `test_run_persists_history_on_send_failure`: mock bot raising `TelegramError`; assert `notified_at=NULL` em history; assert log `ERROR`.
  - `test_run_uses_active_locale`: setar locale `en-US` no DB; assert formatter chamado com `locale="en-US"`.
- [ ] LLM mockado via `respx` strict + chat `MagicMock` em todos os testes que tocam formatter; CI nunca chama LLM real.
- [ ] Telegram mockado: `Bot.send_message` é `AsyncMock`. Nenhum teste faz HTTP outbound real.

---

## Fora do Escopo

- **Regras determinísticas**: feature 47 (`AlertCatalogService.evaluate`).
- **Formatter LLM**: feature 48 (`AlertFormatterService.format`).
- **Persistência + dedup com `alert_history`**: feature 52 (`AlertHistoryRepository.filter_new`, `persist_with_notified_at`). Esta feature consome a interface; dependência hard.
- **Job diário de fechamento de fatura** (`draft → closed`): feature 50.
- **Cleanup de sessões expiradas** (5min): feature 51.
- **Multi-usuário** (broadcast a múltiplos `authorized_user`): MVP envia ao primeiro autorizado. Pós-MVP iterar.
- **Backoff em send_message falho**: APScheduler dispara de novo na próxima janela; sem retry interno.
- **Customização de horário pelo usuário** (env exposto): MVP usa horários fixos; trocar exige editar cron expr no código.
