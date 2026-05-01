# Tasks — Feature 50: invoice_closing_job

## Antes de Começar

Ler antes de escrever qualquer código:

- `CLAUDE.md` — convenções gerais. Especificamente:
  - Camadas: `scheduler/jobs/` é controller fino; serviço (`CardsService`) faz o trabalho.
  - Exemplo do contrato em `polaris/scheduler/jobs/monthly_materialization.py`.
- `.specs/features/50_invoice_closing_job/spec.md` — contrato e critérios.
- `.specs/prd.md` §5.1.5 (linhas 195–250): regra de transição `draft → closed`.
- `.specs/schema.md` invariantes "Cartão de crédito" (linha 397 confirma a única rota).
- `polaris/cards/service.py::CardsService.close_due_invoices` — service já existe (feature 23). Conferir assinatura `(today: date) -> list[Invoice]`.
- `polaris/cards/domain/invoice.py::Invoice.close()` — método de domínio que faz transição de estado. Não duplicar.
- `polaris/scheduler/registry.py` + `polaris/scheduler/runner.py` — feature 45.
- `polaris/scheduler/jobs/monthly_materialization.py` — exemplo de job UoW.
- `tests/integration/scheduler/test_runner.py` + `tests/integration/scheduler/test_morning_evening_jobs.py` — patterns de teste com scheduler real + `add_immediate_job_for_tests`.
- `tests/integration/cards/...` — fixtures que criam `credit_card_invoice` (se houver helper, reusar).
- `.specs/notes.md` — "Re-upload de fatura preserva `status=closed`" (esta feature 50 é a única que faz a transição).

---

## Plano de Execução

2 grupos. **TDD aplica.**

- **Grupo 1 (sequencial):** testes do job. **Pausa para aprovação.**
- **Grupo 2 (sequencial):** implementação do wrapper + registro no `__init__.py`.

Não há paralelização significativa — feature pequena (1 wrapper + 1 import).

---

### Grupo 1 — Testes (one agent)

**Tarefa:** Escrever testes antes da implementação.

1. Criar `tests/integration/scheduler/test_invoice_closing_job.py`:
   - Imports: `from polaris.scheduler import registry; from polaris.scheduler.jobs import invoice_closing` (após reset).
   - Fixture autouse `_reset` que faz `registry._reset_for_tests()` antes/depois.
   - Fixture autouse para env vars `TELEGRAM_BOT_TOKEN`/`LLM_API_KEY` (padrão do projeto, ver feature 45).
   - `test_job_registered`: importa o módulo de job (forçando re-execução do decorator); afirma `_REGISTERED_JOBS` contém `("0 2 * * *", run_invoice_closing)` com `module.name` exato.
   - `test_run_closes_due_invoices`: usa `integration_db_session` + helpers para criar 2 invoices `draft`:
     - `inv_due` com `closing_date == date(2026,5,1)`
     - `inv_future` com `closing_date == date(2026,5,15)`
     Chama `run_invoice_closing(today=date(2026,5,1))`. Afirma `inv_due.status == 'closed'` e `inv_future.status == 'draft'`.
   - `test_run_idempotent`: chama 2x; via `caplog`/log sink afirma `closed_count=N` na 1ª e `closed_count=0` na 2ª.
   - `test_run_handles_failure_with_rollback`: monkeypatch `CardsService.close_due_invoices` → `raise RuntimeError("boom")`; afirma exceção propaga; afirma DB inalterado (re-query a invoice e ela continua `draft`); afirma `logger.exception` foi chamado.
   - `test_run_callable_directly`: chamada com `today` explícito funciona (decorator preserva signature).
   - `test_runs_via_scheduler_start`: `polaris.scheduler.start()`, depois `runner.add_immediate_job_for_tests(run_invoice_closing, delay_seconds=0.3)`, espera execução, afirma side effect (1 invoice transicionada).
2. **Não** testar `CardsService.close_due_invoices` em si (já tem testes na feature 23). Esta feature só assevera o **wiring** entre cron + service.
3. Rodar `.venv/bin/pytest tests/integration/scheduler/test_invoice_closing_job.py -v`. Vermelho esperado.

**Convenções obrigatórias:**

- LLM mockado strict (`respx`) — embora esta feature não use LLM, manter o pattern do projeto.
- Sem chamadas outbound reais.
- Pydantic v2.

**Parar após criar os testes. Aguardar aprovação.**

---

### Grupo 2 — Implementação (one agent, model: haiku)

**Tarefa:** Criar `polaris/scheduler/jobs/invoice_closing.py` + registrar no `__init__.py`.

1. Criar `polaris/scheduler/jobs/invoice_closing.py`:
   ```python
   from __future__ import annotations

   from datetime import date

   from loguru import logger

   from polaris.cards import CardsService
   from polaris.db import engine as _engine_module
   from polaris.scheduler import scheduled


   @scheduled(cron="0 2 * * *")
   def run_invoice_closing(today: date | None = None) -> None:
       effective_today = today or date.today()
       with _engine_module.get_session() as session:
           try:
               closed = CardsService(session).close_due_invoices(effective_today)
               session.commit()
               if closed:
                   logger.info(
                       "invoice_closing fired closed_count={} today={}",
                       len(closed), effective_today.isoformat(),
                   )
               else:
                   logger.info(
                       "invoice_closing: no due invoices today={}",
                       effective_today.isoformat(),
                   )
           except Exception:
               session.rollback()
               logger.exception(
                   "invoice_closing failed today={}", effective_today.isoformat()
               )
               raise
   ```
2. Modificar `polaris/scheduler/jobs/__init__.py` — adicionar:
   ```python
   from polaris.scheduler.jobs import invoice_closing as _invoice_closing
   ```
   Mantendo o pattern dos outros side-effect imports (feature 49 já adicionou monthly/morning/evening).
3. Confirmar que `CardsService` está exportado em `polaris/cards/__init__.py`. Se não, adicionar (não é obrigatório criar `polaris/cards/__init__.py` novo — só re-export se faltar).
4. Rodar `.venv/bin/pytest tests/integration/scheduler/test_invoice_closing_job.py -v` — verde.
5. Rodar `.venv/bin/pytest -q` — sem regressão.
6. `ruff format . && ruff check --fix --unsafe-fixes --select F401,I .`
7. `ruff check polaris/scheduler tests/integration/scheduler` — zero erros.

**Convenções obrigatórias:**

- Código em inglês.
- `loguru` (sem `print`).
- `from __future__ import annotations`.
- Sem docstrings triviais. Sem comentários óbvios.
- Sem feature flag / shim.

---

## Condição de Conclusão

- Todos os critérios de aceitação em `spec.md` satisfeitos.
- `pytest tests/integration/scheduler/test_invoice_closing_job.py -v` verde.
- `pytest -q` sem regressão.
- `ruff check` zero erros.
- Atualizar `.specs/state.md`: feature 50 status `concluida`.
