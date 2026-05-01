# Tasks — Feature 45: alerts_scheduler

## Antes de Começar

Ler antes de escrever qualquer código:

- `CLAUDE.md` — convenções gerais; **importante** ler especificamente:
  - Layout de `polaris/scheduler/` (linhas 53–58 do CLAUDE.md): `registry.py`, `runner.py`, `jobs/`.
  - "Camadas — controller / service / domain / repository" — `scheduler/jobs/` é entrypoint (controller fino), abre sessão e chama service. O exemplo de `invoice_closing.py` (lines 156–166) ilustra o contrato.
- `.specs/features/45_alerts_scheduler/spec.md` — contrato e critérios.
- `.specs/prd.md` §5.4.1 (linhas 336–351): janelas 08h / 20h / 5min; arquitetura determinística + LLM apenas se disparou.
- `.specs/prd.md` §7.5.2 (linhas 1025–1040): env var `TIMEZONE` default `America/Sao_Paulo`.
- `polaris/scheduler/__init__.py` — atualmente vazio.
- `polaris/scheduler/jobs/monthly_materialization.py` — exemplo do contrato de job (já existe, **não decorar nesta feature**; o `@scheduled` entra na 49).
- `polaris/cli/main.py::run_command` — onde plugar `scheduler.start()` / `shutdown()`.
- `polaris/config/settings.py::Settings.timezone` — campo já existe.
- `pyproject.toml` linha 21 — `apscheduler` já em `dependencies`.
- Documentação mental do APScheduler 3.x: `BackgroundScheduler(timezone=...)`, `scheduler.add_job(func, CronTrigger.from_crontab(expr, timezone=...), id=..., replace_existing=True, coalesce=True, max_instances=1)`, `scheduler.start()`, `scheduler.shutdown(wait=True)`.

---

## Plano de Execução

3 grupos. **TDD aplica** (decorator + registry + start/shutdown são lógica testável).

- **Grupo 1 (sequencial):** testes unitários do `registry` + integration tests de `start`/`shutdown`. **Pausa para aprovação.**
- **Grupo 2 (sequencial após aprovação):** implementação de `registry.py` + `runner.py` + `__init__.py`.
- **Grupo 3 (sequencial após Grupo 2):** integração com `polaris/cli/main.py::run_command`.

---

### Grupo 1 — Testes (one agent)

**Tarefa:** Escrever os testes antes da implementação.

1. Criar `tests/unit/scheduler/__init__.py` (vazio) e `tests/unit/scheduler/test_registry.py` cobrindo:
   - `test_scheduled_decorator_registers_function`: `@scheduled("0 8 * * *")` aplicado a `def f()` adiciona `("0 8 * * *", f)` em `registry._REGISTERED_JOBS`.
   - `test_scheduled_decorator_preserves_function_signature_and_returns`: chamar `f(arg=1)` direto retorna o valor original; `f.__name__` e `f.__doc__` preservados (via `functools.wraps`).
   - `test_scheduled_decorator_idempotent_on_same_function`: aplicar `@scheduled("0 8 * * *")` duas vezes na mesma função (`@scheduled("0 8 * * *")` empilhado) ou re-importar o módulo não duplica em `_REGISTERED_JOBS`. Chave: `f"{func.__module__}.{func.__name__}"`.
   - `test_reset_for_tests_clears_registry`: registrar duas funções; chamar `registry._reset_for_tests()`; lista vazia.
   - `test_decorator_does_not_validate_cron_at_import_time`: `@scheduled("not a cron")` aplicado **não** levanta exceção.
   - Cada teste usa `registry._reset_for_tests()` em `autouse=True` fixture.
2. Criar `tests/integration/scheduler/__init__.py` (vazio) e `tests/integration/scheduler/test_runner.py` cobrindo:
   - `test_start_runs_registered_job_at_next_run_time`:
     - registra função `def increment(): counter[0] += 1` com cron qualquer (não importa, vai sobrescrever).
     - chama `start()`, depois manualmente `scheduler._scheduler.modify_job(job_id, next_run_time=datetime.now(tz) + timedelta(seconds=1))`.
     - aguarda até 3s (loop com `time.sleep(0.1)` + checagem do counter).
     - assert `counter[0] == 1`. Chama `shutdown()`.
     - **Alternativa preferida** (mais limpa): expor `runner.add_immediate_job(func)` helper de teste que usa `DateTrigger(run_date=now + 1s)` ao invés de mexer em `_scheduler` interno. Decidir o padrão e implementar.
   - `test_start_twice_raises_already_running`: `start()` + `start()` → `SchedulerAlreadyRunningError`.
   - `test_shutdown_without_start_is_noop`: `shutdown()` direto não levanta.
   - `test_start_logs_count_and_tz`: usar `caplog` (com handler loguru→stdlib pattern já presente nos testes de áudio); assert linha `"scheduler started"` com TZ correta.
   - `test_invalid_cron_logs_and_continues`:
     - registrar 1 job com cron válido + 1 com cron `"abc"`.
     - `start()` não levanta; o válido fica registrado (`scheduler._scheduler.get_jobs()` retorna 1 job).
     - log `ERROR` com nome do job inválido.
   - `test_runner_uses_settings_timezone`: setar `monkeypatch.setenv("TIMEZONE", "UTC")` + `get_settings.cache_clear()`. `start()` cria scheduler com `timezone == ZoneInfo("UTC")` (assert via `scheduler._scheduler.timezone`).
   - Cleanup `shutdown()` em `finally` de cada teste.
3. Não criar testes para `cli/main.py` ainda (Grupo 3 cobre); manter o escopo do Grupo 1 só em scheduler.
4. Rodar `pytest tests/unit/scheduler tests/integration/scheduler -v`. Esperado: **todos vermelhos** (módulos ainda não existem).

**Parar após criar os testes. Não implementar a lógica de produção. Aguardar aprovação do usuário.**

---

### Grupo 2 — Registry + runner (one agent)

**Tarefa:** Implementar `polaris/scheduler/registry.py` + `runner.py` + `__init__.py`.

1. Criar `polaris/scheduler/registry.py`:
   ```python
   from __future__ import annotations

   from collections.abc import Callable
   from functools import wraps
   from typing import Any

   _REGISTERED_JOBS: list[tuple[str, Callable[..., Any]]] = []
   _SEEN: set[str] = set()


   def scheduled(cron: str) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
       def decorator(func: Callable[..., Any]) -> Callable[..., Any]:
           job_id = f"{func.__module__}.{func.__name__}"
           if job_id not in _SEEN:
               _SEEN.add(job_id)
               _REGISTERED_JOBS.append((cron, func))

           @wraps(func)
           def wrapper(*args: Any, **kwargs: Any) -> Any:
               return func(*args, **kwargs)

           return wrapper

       return decorator


   def _reset_for_tests() -> None:
       _REGISTERED_JOBS.clear()
       _SEEN.clear()
   ```
2. Criar `polaris/scheduler/runner.py`:
   ```python
   from __future__ import annotations

   from zoneinfo import ZoneInfo

   from apscheduler.schedulers.background import BackgroundScheduler
   from apscheduler.triggers.cron import CronTrigger
   from loguru import logger

   from polaris.config import get_settings
   from polaris.scheduler.registry import _REGISTERED_JOBS

   _SCHEDULER: BackgroundScheduler | None = None


   class SchedulerAlreadyRunningError(RuntimeError):
       pass


   def start() -> None:
       global _SCHEDULER
       if _SCHEDULER is not None and _SCHEDULER.running:
           raise SchedulerAlreadyRunningError("scheduler already started")

       tz = ZoneInfo(get_settings().timezone)
       _SCHEDULER = BackgroundScheduler(timezone=tz)

       registered = 0
       for cron_expr, func in _REGISTERED_JOBS:
           job_id = f"{func.__module__}.{func.__name__}"
           try:
               trigger = CronTrigger.from_crontab(cron_expr, timezone=tz)
               _SCHEDULER.add_job(
                   func,
                   trigger,
                   id=job_id,
                   replace_existing=True,
                   coalesce=True,
                   max_instances=1,
               )
               registered += 1
           except Exception:
               logger.exception(
                   "scheduler failed to register job={} cron={}", job_id, cron_expr
               )

       _SCHEDULER.start()
       logger.info("scheduler started with {} jobs tz={}", registered, tz.key)


   def shutdown() -> None:
       global _SCHEDULER
       if _SCHEDULER is None:
           return
       try:
           _SCHEDULER.shutdown(wait=True)
       finally:
           _SCHEDULER = None
       logger.info("scheduler shutdown")


   def _reset_for_tests() -> None:
       global _SCHEDULER
       if _SCHEDULER is not None and _SCHEDULER.running:
           try:
               _SCHEDULER.shutdown(wait=False)
           except Exception:
               pass
       _SCHEDULER = None
   ```
3. Criar `polaris/scheduler/__init__.py`:
   ```python
   from polaris.scheduler.registry import scheduled
   from polaris.scheduler.runner import (
       SchedulerAlreadyRunningError,
       shutdown,
       start,
   )

   __all__ = ["SchedulerAlreadyRunningError", "scheduled", "shutdown", "start"]
   ```
4. Para o teste de execução imediata (`test_start_runs_registered_job_at_next_run_time`), expor um helper em `runner.py` apenas para uso de testes:
   ```python
   from datetime import datetime, timedelta

   from apscheduler.triggers.date import DateTrigger


   def add_immediate_job_for_tests(func, *, delay_seconds: float = 0.5) -> str:
       global _SCHEDULER
       if _SCHEDULER is None:
           raise RuntimeError("scheduler not started")
       job_id = f"test.{func.__name__}.{id(func)}"
       run_at = datetime.now(_SCHEDULER.timezone) + timedelta(seconds=delay_seconds)
       _SCHEDULER.add_job(func, DateTrigger(run_date=run_at), id=job_id)
       return job_id
   ```
   Esta função é claramente para testes (sufixo `_for_tests`); não exportada via `__init__.py`.
5. Rodar `pytest tests/unit/scheduler tests/integration/scheduler -v` — todos verdes.
6. Rodar `ruff check polaris/scheduler tests/unit/scheduler tests/integration/scheduler` — zero erros.

**Convenções obrigatórias:**

- Código em inglês.
- `loguru` para logs; sem `print`.
- Sem docstrings em funções triviais.
- Sem comentários explicando o óbvio.
- `from __future__ import annotations` no topo (consistente com restante do projeto).
- Sem feature flags / shims; se mudar interface, atualizar callers (nenhum nesta feature).

---

### Grupo 3 — Integração com `polaris run` (one agent)

**Tarefa:** Plugar `start()` / `shutdown()` em `polaris/cli/main.py`.

1. Em `polaris/cli/main.py`, modificar `run_command`:
   ```python
   @app.command("run")
   def run_command() -> None:
       """Start the Polaris service: auto-migrate then run bot + scheduler."""
       from polaris.db.startup import run_startup_migrations

       try:
           run_startup_migrations()
       except Exception as err:
           raise typer.Exit(code=1) from err

       from polaris import scheduler as _scheduler  # noqa: PLC0415
       from polaris.bot import run_bot_sync  # noqa: PLC0415

       _scheduler.start()
       try:
           run_bot_sync()
       except Exception as err:
           raise typer.Exit(code=1) from err
       finally:
           _scheduler.shutdown()
   ```
2. Não escrever teste novo de smoke do `run_command` — `tests/integration/cli/` provavelmente não existe pra `run` (é o entrypoint blocking). Se houver teste mockando `run_bot_sync`, ajustar pra mockar `_scheduler.start`/`shutdown` também.
3. Rodar `pytest -q` — confirmar zero regressão. Em particular, verificar que `tests/integration/cli/` (se existir) ainda passa.
4. Rodar `ruff check polaris/cli/main.py` — verde.

---

## Condição de Conclusão

- Todos os critérios de aceitação em `spec.md` satisfeitos.
- `pytest tests/unit/scheduler tests/integration/scheduler -v` verde.
- `pytest -q` (suíte completa) sem regressão.
- `ruff check polaris/scheduler tests/unit/scheduler tests/integration/scheduler polaris/cli/main.py` zero erros.
- `polaris run` (smoke local opcional) inicia sem erros — scheduler reporta `"scheduler started with 0 jobs"` em INFO (nenhum job decorado ainda — features 47/49/50/51/52 vão preencher).
- Atualizar `.specs/state.md`: feature 45 status `concluida`.
