# Tasks — Feature 49: morning_evening_jobs

## Antes de Começar

Ler antes de escrever qualquer código:

- `CLAUDE.md` — convenções gerais. Especificamente:
  - Camadas: `scheduler/jobs/` é **controller** (entrypoint fino) — abre sessão, chama service, commita ou rolla. Exemplo já no repo: `polaris/scheduler/jobs/monthly_materialization.py`.
  - "1 invocação de entrypoint = 1 transação" — o job é o entrypoint.
- `.specs/features/49_morning_evening_jobs/spec.md` — contrato.
- `.specs/features/45_alerts_scheduler/spec.md` + `tasks.md` — entender o decorator `@scheduled` (já implementado).
- `.specs/features/47_alert_catalog_rules/spec.md` — assinatura de `AlertCatalogService.evaluate`.
- `.specs/features/48_alert_formatter_llm/spec.md` — assinatura de `AlertFormatterService.format`.
- `.specs/features/52_alert_history_dedup/spec.md` — assinatura esperada de `AlertHistoryRepository.filter_new` e `persist_with_notified_at` (mesma sessão de specing — pode ser stubbado se a 52 não estiver pronta no momento da execução).
- `.specs/prd.md` §5.4.1 (336–351) e §9.5 (1460–1478).
- `polaris/scheduler/registry.py` — decorator `@scheduled` (idempotente por `module.name`).
- `polaris/scheduler/runner.py` — `start()`/`shutdown()`/`add_immediate_job_for_tests`.
- `polaris/scheduler/jobs/monthly_materialization.py` — exemplo de job UoW (vai ganhar o decorator nessa feature).
- `polaris/bot/sender.py` — `async def send_message(bot, chat_id, text)`.
- `polaris/bot/runner.py` — como o bot Application é construído (pra inferir como obter `Bot` instance fora do handler).
- `polaris/users/...` ou `polaris/db/models/authorized_user.py` — `AuthorizedUserRepository` (existir; conferir API).
- `polaris/i18n/translator.py` — locale ativo via `LocaleService` ou similar.
- `tests/integration/scheduler/test_runner.py` — pattern de teste com `BackgroundScheduler` real + `add_immediate_job_for_tests`.
- `.specs/notes.md` — "Imports lazy entre slices" + "Subcomandos administrativos da CLI não disparam `run_startup_migrations`" (relevante porque `start()` da feature 45 só roda em `polaris run`).

---

## Plano de Execução

3 grupos. **TDD aplica.**

- **Grupo 1 (sequencial):** testes do dispatcher + dos jobs. **Pausa para aprovação.**
- **Grupo 2 (paralelo, 2 sub-grupos):** (A) `AlertDispatcher` + integração com 47/48/52; (B) os 3 wrappers `scheduler/jobs/*`.
- **Grupo 3 (sequencial):** wire-up no `scheduler.start()`, lint.

**Dependências externas:** features 47 e 48 devem estar `concluida` antes do build desta. Feature 52 pode estar `pendente` no momento — tasks.md inclui um stub temporário com `# TODO(feature 52)`.

---

### Grupo 1 — Testes (one agent)

**Tarefa:** Escrever testes antes da implementação.

1. Criar `tests/integration/alerts/test_dispatcher.py`:
   - Setup: `integration_db_session` + `AlertConfigService.bootstrap_defaults()` para que `evaluate` ache configs válidos.
   - Mocks: `AlertCatalogService.evaluate` via monkeypatch retorna lista controlada; `AlertFormatterService.format` via monkeypatch retorna `"Mensagem"`. `bot` é `AsyncMock` com `send_message`.
   - Testes:
     - `test_run_no_triggers_returns_early`: `evaluate` retorna `[]`; assert `send_message` não chamado; resultado tem `sent=False`.
     - `test_run_calls_evaluate_format_send_in_order`: 2 triggers; afirma `send_message` chamado uma vez com `chat_id` e o `message` retornado pelo formatter.
     - `test_run_filters_via_history_passthrough_when_stub`: stub `_filter_new_passthrough` (ou `AlertHistoryRepository.filter_new` mockado) retorna subset; formatter chamado com subset.
     - `test_run_skips_send_when_no_authorized_user`: 0 `authorized_user`; assert `WARNING "no authorized user"`; assert `send_message` não chamado.
     - `test_run_handles_telegram_error`: `send_message` raises `TelegramError`; assert `ERROR` log; resultado `sent=False`; `notified_at` não setado (delegado à 52, mas asseverar via mock que o método foi chamado **sem** `notified_at`).
     - `test_run_uses_active_locale`: setar locale `en-US`; afirma formatter chamado com `locale="en-US"`.
2. Criar `tests/integration/scheduler/test_morning_evening_jobs.py`:
   - `test_jobs_registered`: `import polaris.scheduler.jobs as jobs; from polaris.scheduler import registry; registry._reset_for_tests(); importlib.reload(jobs)`. Afirma `_REGISTERED_JOBS` tem 3 entradas com crons `("0 8 * * *", "0 20 * * *", "0 1 1 * *")`.
   - `test_morning_runs_dispatcher`: monkeypatch `AlertDispatcher.run` → captura args; chama `run_morning_alerts()` direto (síncrono); afirma `header="morning"`.
   - `test_evening_runs_dispatcher`: idem com `header="evening"`.
   - `test_monthly_materialization_decorated_callable_directly`: `run_monthly_materialization(today=date(2026,5,1))` ainda funciona (não quebra ao adicionar decorator); reusa fixtures de `tests/integration/expenses/...` se existir.
   - `test_jobs_registered_via_scheduler_start`: `registry._reset_for_tests(); import polaris.scheduler.jobs; polaris.scheduler.start()`; afirma `runner._SCHEDULER.get_jobs()` ids contém os 3; `shutdown()`.
3. **Não** testar 47/48/52 internamente (já têm seus próprios testes).
4. Rodar testes: vermelho esperado.

**Convenções obrigatórias:**

- LLM mockado via `respx` strict + chat `MagicMock`.
- Telegram mockado via `AsyncMock`.
- Sem chamadas HTTP outbound reais.
- Pydantic v2.

**Parar após criar os testes. Aguardar aprovação.**

---

### Grupo 2 — Implementação (2 subagents em paralelo)

#### Grupo 2A — `AlertDispatcher` (subagente 1, model: sonnet)

**Tarefa:** Implementar `AlertDispatcher` orquestrando 47/48/52 + bot.

1. Criar `polaris/alerts/domain/services/dispatcher.py`:
   ```python
   @dataclass(frozen=True)
   class AlertDispatchResult:
       triggers: list[AlertTrigger]
       sent: bool

   class AlertDispatcher:
       def __init__(
           self,
           session: Session,
           *,
           bot: Bot | None = None,
           catalog: AlertCatalogService | None = None,
           formatter: AlertFormatterService | None = None,
           history: AlertHistoryRepository | None = None,
           authorized_users: AuthorizedUserRepository | None = None,
           locale_service: LocaleService | None = None,
       ) -> None: ...

       def run(
           self,
           *,
           now: datetime,
           header: Literal["morning","evening","generic"],
       ) -> AlertDispatchResult: ...
   ```
2. Pipeline em `run`:
   - `triggers = catalog.evaluate(now.date())` → `if not triggers: log INFO; return`.
   - `new = history.filter_new(triggers)` (stubbed `# TODO(feature 52)` se 52 não pronta — passthrough).
   - `if not new: log INFO "alerts: all dedup'd"; return`.
   - `locale = locale_service.get_active().code`.
   - `message = formatter.format(new, locale=locale, header=header)`.
   - `chat_id = self._resolve_chat_id()` → se `None`, log warning, persiste `notified_at=None` para todos os `new`, return.
   - `try: asyncio.run(send_message(bot, chat_id, message)); notified = now` → `except TelegramError: log ERROR; notified = None`.
   - `history.persist_with_notified_at(new, notified_at=notified)`.
   - `return AlertDispatchResult(triggers=new, sent=notified is not None)`.
3. `_resolve_chat_id()`: lê `authorized_users.list_all()`; retorna `users[0].telegram_user_id` ou `None`. Reusa `polaris/users/repository.py` se existir; caso contrário ler `Settings.authorized_telegram_ids`.
4. `_get_bot_lazy()` helper module-level (não no dispatcher) que constrói `Bot(token=Settings.telegram_bot_token)` lazy — só quando `bot=None` no construtor; cacheado em singleton process-wide.
5. Importar `Bot` lazy (top-level `from telegram import Bot` ok, já é dep do projeto).

**Convenções:**

- `loguru` (sem PII).
- Sem docstrings triviais.
- Pydantic v2 não aplica aqui (interno; não há IO estruturado novo).
- Código em inglês.

#### Grupo 2B — Wrappers de scheduler/jobs (subagente 2, model: haiku)

**Tarefa:** Criar os 3 wrappers cron.

1. Criar `polaris/scheduler/jobs/morning_alerts.py`:
   ```python
   from __future__ import annotations
   from datetime import UTC, datetime
   from loguru import logger
   from polaris.alerts.domain.services.dispatcher import AlertDispatcher
   from polaris.db import engine as _engine_module
   from polaris.scheduler import scheduled

   @scheduled(cron="0 8 * * *")
   def run_morning_alerts() -> None:
       _run("morning")

   def _run(header: str) -> None:
       now = datetime.now(UTC)
       with _engine_module.get_session() as session:
           try:
               result = AlertDispatcher(session).run(now=now, header=header)
               session.commit()
               logger.info(
                   "alerts.{} fired triggers={} sent={}",
                   header, len(result.triggers), result.sent,
               )
           except Exception:
               session.rollback()
               logger.exception("alerts.{} failed", header)
   ```
   Decisão: extrair `_run` privado pra evitar duplicação entre morning/evening.
2. Criar `polaris/scheduler/jobs/evening_alerts.py`:
   ```python
   @scheduled(cron="0 20 * * *")
   def run_evening_alerts() -> None:
       from polaris.scheduler.jobs.morning_alerts import _run
       _run("evening")
   ```
3. Modificar `polaris/scheduler/jobs/monthly_materialization.py` — adicionar import + decorator:
   ```python
   from polaris.scheduler import scheduled

   @scheduled(cron="0 1 1 * *")
   def run_monthly_materialization(*, today: date | None = None) -> None: ...
   ```
   Manter assinatura e corpo intactos.
4. Atualizar `polaris/scheduler/jobs/__init__.py`:
   ```python
   from polaris.scheduler.jobs import (
       evening_alerts as _evening,
       monthly_materialization as _monthly,
       morning_alerts as _morning,
   )
   __all__: list[str] = []
   ```
   (Imports populam o registry via side-effect.)

**Convenções:** mesmas do CLAUDE.md.

---

### Grupo 3 — Wire-up + lint (one agent, model: haiku)

**Tarefa:** Garantir que `start()` consegue ver os 3 jobs registrados.

1. Modificar `polaris/scheduler/runner.py::start()` (adição mínima):
   ```python
   def start() -> None:
       global _SCHEDULER
       if _SCHEDULER is not None and _SCHEDULER.running:
           raise SchedulerAlreadyRunningError("scheduler already started")

       # Side-effect import populates _REGISTERED_JOBS.
       import polaris.scheduler.jobs  # noqa: F401, PLC0415

       tz = ZoneInfo(get_settings().timezone)
       ...
   ```
   (Lazy — preserva `polaris --version` em ambientes sem env de DB; o import só acontece em `start()`, que só é chamado pelo `polaris run`.)
2. Verificar via teste manual: `.venv/bin/polaris --version` segue retornando sem exigir env de DB.
3. Rodar `.venv/bin/pytest tests/integration/alerts/test_dispatcher.py tests/integration/scheduler -v`. Verde.
4. Rodar `.venv/bin/pytest -q`. Sem regressão.
5. `ruff format . && ruff check --fix --unsafe-fixes --select F401,I .`
6. `ruff check polaris/alerts polaris/scheduler tests/integration/alerts tests/integration/scheduler` — zero erros.

---

## Condição de Conclusão

- Todos os critérios de `spec.md` satisfeitos.
- `pytest tests/integration/alerts tests/integration/scheduler -v` verde.
- `pytest -q` sem regressão.
- `polaris --version` ainda funciona em ambiente sem env (preserva contrato da feature 03 + 45).
- `ruff check` zero erros.
- Atualizar `.specs/state.md`: feature 49 status `concluida`.
