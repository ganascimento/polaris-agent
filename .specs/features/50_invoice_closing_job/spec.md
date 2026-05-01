# Feature 50 — invoice_closing_job

## Objetivo

Job cron diário que **transiciona faturas de cartão de `draft` para `closed`** quando `closing_date <= today`. Esta é a **única** rota oficial de fechamento de fatura no MVP ([notes.md](../../notes.md): "Feature `50_invoice_closing_job` é a única que transiciona `draft → closed`"). O job lê `credit_card_invoice` em `draft`, chama `CardsService.close_due_invoices(today)` (já existe — feature 23 implementou), commita por execução, e loga métricas. **Sem LLM, sem envio direto** — o evento `invoice_closed` que aparece no Telegram é gerado pelo alerta `invoice_closed` (feature 47) detectando faturas com `status == 'closed' AND closing_date == today` na próxima janela das 08h/20h. Esta feature só faz a transição de estado.

Destrava: feature 47 alerta `invoice_closed` passa a ter eventos pra detectar. Use_cases.md §3 ("Fatura nasce como `draft`; auto-fechamento pelo job diário") fica satisfeito.

---

## Referência nos Specs

- prd.md: §5.1.5 (Fatura do cartão de crédito — `draft` vs `closed`, transição automática quando `closing_date <= today`)
- prd.md: §5.4.1 (Arquitetura baseada em jobs agendados — outros jobs além de 08h/20h/cleanup)
- schema.md: `credit_card_invoice` (`status` enum `draft|closed`, `closing_date` date), invariantes "Cartão de crédito" ("Toda `credit_card_invoice` nasce com `status = draft`. Transição pra `closed` acontece (a) por job diário quando `closing_date <= today` ou (b) implicitamente quando o usuário sobe a fatura oficial cuja data já passou do fechamento.")
- tools.md: nenhuma tool implementada
- use_cases.md: §3 (`auto-fechamento pelo job diário`)

---

## Arquivos Envolvidos

**Criar:**

- `polaris/scheduler/jobs/invoice_closing.py` — `@scheduled(cron="0 2 * * *") def run_invoice_closing(today: date | None = None) -> None`. Cron 02h00 (após o job mensal de 01h, antes do morning de 08h). UoW: abre sessão, chama `CardsService.close_due_invoices`, commita ou rolla.
- `tests/integration/scheduler/test_invoice_closing_job.py` — testes do registro do job + comportamento end-to-end com `integration_db_session`.

**Modificar:**

- `polaris/scheduler/jobs/__init__.py` — importar o novo módulo para popular `_REGISTERED_JOBS`.

---

## Critérios de Aceitação

**Registro:**

- [ ] Importar `polaris.scheduler.jobs` (ou diretamente `polaris.scheduler.jobs.invoice_closing`) adiciona `("0 2 * * *", run_invoice_closing)` em `_REGISTERED_JOBS`.
- [ ] Cron expression `"0 2 * * *"` — 02h00 todos os dias, no `Settings.timezone`. Justificativa: roda **antes** dos jobs de alerta das 08h/20h (feature 49) para que o alerta `invoice_closed` (feature 47) já enxergue o status atualizado quando rodar.
- [ ] `run_invoice_closing(today=date(2026,5,1))` chamado direto continua funcionando (decorator preserva signature via `functools.wraps`).

**Comportamento do job:**

- [ ] Pipeline:
  1. Resolve `today = today or date.today()`.
  2. Abre `Session` via `_engine_module.get_session()`.
  3. Chama `closed = CardsService(session).close_due_invoices(today)`.
  4. `session.commit()`.
  5. Log `INFO "invoice_closing fired closed_count={} today={}"`.
  6. `except Exception: session.rollback(); logger.exception(...); raise` — APScheduler captura.

- [ ] Idempotência: chamar 2x consecutivos no mesmo `today` gera 1 transição na 1ª e 0 na 2ª (`close_due_invoices` filtra por `status == 'draft'`). Já garantido pelo service da feature 23; esta feature só **não pode quebrar** essa garantia (não pré-filtrar de outra forma, não inverter a lógica).
- [ ] Reusa **apenas** `CardsService.close_due_invoices` — não duplica SQL nem domínio. Toda lógica de invariante (`Invoice.close()`) já mora em `polaris/cards/domain/`.

**Observabilidade:**

- [ ] `INFO "invoice_closing fired closed_count={N} today={iso_date}"`.
- [ ] Quando `closed_count == 0`, ainda loga `INFO` (auditoria) — mas em uma linha curta (`"invoice_closing: no due invoices today"`).
- [ ] Sem PII; sem `card_id`/`invoice_id` no log info-level (esses só em `DEBUG` se necessário).

**Testes:**

- [ ] `test_jobs_registered`: import `polaris.scheduler.jobs` (após reset); afirma `("0 2 * * *", run_invoice_closing)` está em `_REGISTERED_JOBS`.
- [ ] `test_run_closes_due_invoices`: setup DB com 2 invoices `draft` (uma com `closing_date == today`, outra com `closing_date > today`); chama `run_invoice_closing(today=...)`; afirma a primeira está `closed`, a segunda continua `draft`.
- [ ] `test_run_idempotent`: chama 2x; afirma apenas 1 transição efetiva (segundo log `closed_count=0`).
- [ ] `test_run_handles_failure_with_rollback`: monkeypatch `CardsService.close_due_invoices` para `raise RuntimeError`; afirma `session.rollback()` chamado (ou afirma que DB está intacto após exceção).
- [ ] `test_run_callable_directly`: chamada com `today` explícito funciona (decorator transparente).
- [ ] `test_runs_via_scheduler_start`: `polaris.scheduler.start()` registra o job no `BackgroundScheduler`; usar `add_immediate_job_for_tests` para validar execução end-to-end.

---

## Fora do Escopo

- **Notificação ao usuário** sobre fatura fechada: feature 47 (alert `invoice_closed`) + 49 (job 08h envia).
- **Re-abertura de fatura `closed`** (estornos retroativos): notes.md já documenta que `InvoiceRepository.upsert_invoice` preserva `status=closed` em re-uploads. Pós-MVP avaliar UI específica.
- **Atualização de `last_invoice_id` em `credit_card`** (se houver tal campo): se já existe, é parte do `Invoice.close()`; esta feature não toca.
- **Métricas em `ingestion_log`**: fechamento não é ingestão.
- **Resolução de `closing_day` faltando**: parser de fatura (feature 20) já preenche `credit_card.closing_day` ao ingerir a primeira fatura. Job confia no estado.
