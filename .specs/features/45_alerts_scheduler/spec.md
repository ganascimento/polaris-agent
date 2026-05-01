# Feature 45 — alerts_scheduler

## Objetivo

Subir a infraestrutura de scheduler in-process (APScheduler) que vai disparar todos os jobs de cron do Polaris: alertas matinais (08h), alertas vespertinos (20h), fechamento de fatura diário, materialização mensal e cleanup de sessão a cada 5 min. Esta feature **não implementa job algum** — ela só fornece (a) o `BackgroundScheduler`/`AsyncIOScheduler` configurado com a TZ correta, (b) o decorator `@scheduled(cron=...)` que registra funções no scheduler global, (c) `start()`/`shutdown()` chamados pelo `polaris run`, e (d) garantia de que jobs sobrevivem ao reload do bot. É a feature destrava-tudo de Bloco 1.6: features 47–52 vão simplesmente decorar suas funções com `@scheduled(cron=...)` e funcionar.

---

## Referência nos Specs

- prd.md: §5.4.1 (Arquitetura baseada em jobs agendados — define janelas 08h/20h/5min)
- prd.md: §7.5.2 (env var `TIMEZONE`, default `America/Sao_Paulo`)
- schema.md: nenhuma tabela tocada (scheduler é stateless infra)
- tools.md: nenhuma tool implementada
- use_cases.md: §7 (alertas) — habilita disparo automático; cobertura concreta vem nas features 49/50/51

---

## Arquivos Envolvidos

**Criar:**

- `polaris/scheduler/registry.py` — instância singleton do scheduler + decorator `@scheduled(cron=...)` que adiciona `func` à lista global de jobs registrados na importação do módulo.
- `polaris/scheduler/runner.py` — `start()` / `shutdown()`; `start()` percorre a lista global, instancia o scheduler com TZ de `Settings.timezone`, registra cada job via `scheduler.add_job(func, CronTrigger.from_crontab(expr, timezone=tz))`, e dá `scheduler.start()`. `shutdown()` chama `scheduler.shutdown(wait=True)` idempotente.
- `tests/unit/scheduler/__init__.py` — vazio.
- `tests/unit/scheduler/test_registry.py` — testes do decorator e do registry global.
- `tests/integration/scheduler/__init__.py` — vazio.
- `tests/integration/scheduler/test_runner.py` — testes de `start()`/`shutdown()` com APScheduler real (`BackgroundScheduler`) usando jobs de teste com cron de "1 segundo no futuro" + assert de execução.

**Modificar:**

- `polaris/scheduler/__init__.py` — re-exporta `scheduled`, `start`, `shutdown` para uso pelas features 47–52 e pelo `cli/main.py`.
- `polaris/cli/main.py::run_command` — após `run_startup_migrations()`, antes de `run_bot_sync()`, chamar `polaris.scheduler.start()`. Em `finally` (ou ao retornar), chamar `polaris.scheduler.shutdown()` para limpeza graceful em SIGTERM.
- `polaris/scheduler/jobs/monthly_materialization.py` — **não muda** nesta feature; o registro `@scheduled(cron="0 1 1 * *")` entra na feature 49. Esta feature deixa o decorator disponível mas não decora ninguém.

---

## Critérios de Aceitação

**Decorator `@scheduled`:**

- [ ] `@scheduled(cron="0 8 * * *")` aplicado a uma função adiciona um par `(cron_expr, func)` em `polaris.scheduler.registry._REGISTERED_JOBS` (lista module-level). Aplicar duas vezes a mesma função não duplica (chave: `func.__module__ + "." + func.__name__`).
- [ ] O decorator **não** valida a expressão cron na importação — aceita qualquer string e deixa APScheduler validar em `add_job`. Crons inválidas só falham quando `start()` for chamado.
- [ ] O decorator preserva `__name__`, `__doc__` e signature da função (via `functools.wraps`); chamar a função decorada diretamente executa o body inalterado (não envolve em scheduler — chamada direta = execução normal).
- [ ] `_REGISTERED_JOBS` é populada por **side-effect de import** das slices que possuem jobs (47/49/50/51 vão importar suas próprias slices em `polaris/scheduler/jobs/__init__.py` ou via re-export quando entrarem). Esta feature 45 só define o ponto de extensão.

**Runner `start()` / `shutdown()`:**

- [ ] `polaris.scheduler.start()` cria um `BackgroundScheduler` com `timezone=ZoneInfo(get_settings().timezone)` (PRD §7.5.2 default `America/Sao_Paulo`).
- [ ] `start()` itera `_REGISTERED_JOBS` e registra cada job com `scheduler.add_job(func, CronTrigger.from_crontab(cron_expr, timezone=ZoneInfo(...)), id=job_id, replace_existing=True, coalesce=True, max_instances=1)`. `job_id` é a chave `module.name`.
- [ ] `coalesce=True` + `max_instances=1`: se o container ficar suspenso (laptop dormindo) e várias execuções acumularem, só uma roda; se um job ainda está rodando quando a próxima janela bate, a segunda é skipped.
- [ ] `start()` chamado duas vezes seguidas (idempotência) levanta `SchedulerAlreadyRunningError` (custom). Caller de produção (`cli/main.py`) chama uma vez; caller de teste reseta via `_reset_for_tests()`.
- [ ] `shutdown()` chama `scheduler.shutdown(wait=True)` quando há instância ativa; é no-op quando não há. Não levanta.
- [ ] `start()` e `shutdown()` logam em `INFO`: `"scheduler started with N jobs tz={}"` / `"scheduler shutdown"`. **Não** logam o conteúdo dos jobs.
- [ ] Falha em `add_job` (ex.: cron inválido) loga `ERROR` com nome do job + cron + exception, **não** aborta o `start()` — outros jobs são registrados normalmente. Job pendente fica fora da rotação até o próximo deploy.

**Integração com `polaris run`:**

- [ ] `polaris/cli/main.py::run_command` chama `scheduler.start()` após `run_startup_migrations()` e antes de `run_bot_sync()`.
- [ ] `run_command` envolve `run_bot_sync()` em `try/finally` que chama `scheduler.shutdown()` mesmo em caso de exception ou `SystemExit`.
- [ ] Subcomandos administrativos (`polaris users`, `polaris llm`, etc.) **não** disparam o scheduler (consistente com a convenção do auto-migrate — feature 06 já estabeleceu).

**Configuração:**

- [ ] TZ default `America/Sao_Paulo` (PRD §7.5.2). Override via `TIMEZONE` env já existente — feature 45 só consome.
- [ ] `BackgroundScheduler` (não `AsyncIOScheduler`) — separação clara de threads; o asyncio loop do `python-telegram-bot` fica intocado, e jobs que abrem `Session` SQLite rodam em worker threads sem disputar o loop com o handler de chat.

**Testes:**

- [ ] Unit: `@scheduled("* * * * *")` aplicado a `def f(): return 42` registra `("* * * * *", f)`; reaplicar não duplica; `f()` ainda retorna 42 (decorator transparente).
- [ ] Unit: `_REGISTERED_JOBS` é `list[tuple[str, callable]]` e exposto via `registry._REGISTERED_JOBS`; `_reset_for_tests()` limpa.
- [ ] Unit: chamar `start()` quando já started → `SchedulerAlreadyRunningError`.
- [ ] Integration: registrar uma função `cron="* * * * *"` (toda minuto), iniciar scheduler com TZ=UTC, dar `time.sleep` curto + scheduler com `add_job(..., next_run_time=now + 1s)` para simular execução, asserir que a função foi chamada. (Alternativa, mais robusta: usar `DateTrigger` com `now + 1s` para um job de teste injetado e verificar execução, sem depender de cron real.)
- [ ] Integration: `start()` com cron inválido (ex.: `"abc"`) loga ERROR e **não** levanta; demais jobs (válidos) são registrados.
- [ ] Integration: `shutdown()` chamado sem `start()` é no-op (sem exception).
- [ ] **CI nunca espera tempo real** — usar `next_run_time` explícito ou mock do trigger pra disparo imediato.

---

## Fora do Escopo

- **Implementação dos jobs em si** — feature 47 (regras determinísticas dos 12 alertas), 48 (alert_formatter LLM), 49 (jobs 08h/20h + registro do `monthly_materialization`), 50 (invoice closing), 51 (session cleanup), 52 (alert history + dedup). Esta feature só dá o palco; eles entram em cena depois.
- **Persistência do scheduler em DB** — `JobStore` default é `MemoryJobStore`. Sobrevivência a restart é garantida pela re-importação das slices (jobs são re-registrados via `@scheduled` na importação). PRD §7.5.4 não exige persistência de jobs entre restarts no MVP.
- **Triggers complexos (interval com phase, randomização)** — só `cron` no MVP. Se algum job precisar de interval, adicionar `interval` na feature consumidora.
- **Notificação ao usuário em caso de falha de job** — escopo de feature 51 (cleanup) e 52 (alert_history). Aqui só logamos.
- **Trocar TZ em runtime** — `Settings.timezone` é lido só em `start()`. Mudar o env exige restart. Documentado, não bug.
- **Persistência do estado interno do APScheduler** (last_run, missed runs) — `MemoryJobStore` não persiste. Se um restart acontece exatamente entre `closing_date <= today` e `notify`, a fatura fecha na próxima janela. Aceitável no MVP.
