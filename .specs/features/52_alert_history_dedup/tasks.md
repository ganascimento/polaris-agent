# Tasks — Feature 52: alert_history_dedup

## Antes de Começar

Ler antes de escrever qualquer código:

- `CLAUDE.md` — convenções gerais. Especificamente:
  - "Upsert é regra" — toda criar-ou-atualizar via `polaris.db.upsert.upsert`.
  - "Repository retorna entidade, nunca `Model`" — aqui o tipo de retorno principal é `list[AlertTrigger]` (já é dataclass de domínio).
- `.specs/features/52_alert_history_dedup/spec.md` — contrato.
- `.specs/features/47_alert_catalog_rules/spec.md` — formato de `AlertTrigger` (campos `alert_id`, `dedup_key`, `payload`).
- `.specs/features/49_morning_evening_jobs/spec.md` — onde o `filter_new` é consumido pelo dispatcher.
- `.specs/prd.md` §5.4.1 (336–351), §9.5 (1460–1478).
- `.specs/schema.md` — `alert_history` (linhas 236–250) + invariantes "Chaves únicas" UNIQUE `(alert_id, dedup_key)` (linha 348).
- `polaris/alerts/repository.py::AlertHistoryRepository` — já existe com `list_recent`. **Estender, não reescrever.**
- `polaris/alerts/mapper.py::AlertHistoryMapper` + `AlertHistoryDTO` — base atual.
- `polaris/db/upsert.py::upsert` — assinatura (conferir antes); `update_columns=()` já reusado pelo bootstrap (notes.md "Upsert helper").
- `polaris/db/models/alert_history.py` — model SQLAlchemy. PK é UUID string; constraint `uq_alert_history_alert_dedup`.
- `polaris/alerts/domain/services/triggers.py` (feature 47) — `AlertTrigger` dataclass.
- `polaris/alerts/domain/services/dispatcher.py` (feature 49) — onde substituir o stub.
- `tests/integration/conftest.py` — fixture `integration_db_session`.
- `.specs/notes.md` — "Upsert helper" (`update_columns=[]` ⇒ insert-only); "TZ normalisation no roundtrip SQLite"; "Repositories de tabelas-config strict + graceful".

---

## Plano de Execução

3 grupos. **TDD aplica.**

- **Grupo 1 (sequencial):** testes do repository + integração com dispatcher. **Pausa para aprovação.**
- **Grupo 2 (sequencial):** implementação do `AlertHistoryRepository` estendido + `dedup_policy.py`.
- **Grupo 3 (sequencial):** patch no `AlertDispatcher` (feature 49) para usar real em vez de stub.

Não há paralelização significativa — feature pequena e com 1 ponto de integração externo.

---

### Grupo 1 — Testes (one agent)

**Tarefa:** Escrever testes antes da implementação.

1. Criar `tests/integration/alerts/test_alert_history_dedup.py`:
   - Helper `_trigger(alert_id, dedup_key, payload=None)` constrói `AlertTrigger`.
   - Helper `_insert_history(session, alert_id, dedup_key, *, notified_at, triggered_at=None)` insere linha direto via `AlertHistoryModel`.
   - Fixture `_now = datetime(2026, 5, 1, 12, 0, tzinfo=UTC)`.
   - Casos:
     - `test_filter_new_passes_unseen`: DB vazio + 1 trigger → retorna o trigger.
     - `test_filter_new_blocks_seen_within_ttl`: insere `bills_due_today` notificado há 30min; TTL 1 dia → filtra.
     - `test_filter_new_passes_after_ttl`: insere `overdue_unpaid` notificado há 8 dias; TTL 7 dias → passa.
     - `test_filter_new_passes_when_pending`: insere com `notified_at=NULL` → trigger passa.
     - `test_filter_new_preserves_order`: 3 triggers `[A,B,C]`; `B` filtrado → retorna `[A,C]`.
     - `test_filter_new_uses_per_alert_ttl`: 2 triggers com `alert_id`s diferentes — `installment_freed_next` (TTL infinito) filtra; `bills_due_today` em outro `dedup_key` passa.
     - `test_filter_new_with_explicit_override_window`: força `dedup_window=timedelta(seconds=1)` → todos passam (mesmo dentro de TTL alerta-específico).
     - `test_filter_new_unknown_alert_id_uses_default`: trigger com `alert_id` fora do `DEDUP_TTL` → log `WARNING` e usa default 1 dia.
   - Persist:
     - `test_persist_pending_creates_row_null_notified_at`.
     - `test_persist_with_notified_at_sets_timestamp`.
     - `test_persist_idempotent_on_conflict_pending_then_notified`: 1ª chamada `persist_pending`; 2ª `persist_with_notified_at` → 1 linha; `notified_at` setado.
     - `test_persist_idempotent_on_conflict_notified_then_pending_preserves_notified_at`: 1ª `persist_with_notified_at`; 2ª `persist_pending` → `notified_at` preservada (`update_columns=("payload","triggered_at")`).
   - Mark:
     - `test_mark_notified_updates_existing_row`.
     - `test_mark_notified_warns_for_missing_row`.
   - Smoke E2E:
     - `test_dispatcher_uses_real_filter`: monta `AlertDispatcher` com `AlertHistoryRepository` real (não stub); primeira execução notifica; segunda execução com mesmo trigger → `sent=False` (filtrado). Mocks de bot/formatter mantidos.
2. Rodar: vermelho.

**Convenções obrigatórias:**

- Pydantic v2 onde houver IO estruturado (não há novo aqui — só dataclass existente).
- LLM e Telegram mockados em testes que tocam o dispatcher.
- Sem chamadas outbound reais.

**Parar após criar os testes. Aguardar aprovação.**

---

### Grupo 2 — Implementação do repository + dedup policy (one agent, model: sonnet)

**Tarefa:** Estender `AlertHistoryRepository` + criar `dedup_policy.py`.

1. Criar `polaris/alerts/domain/services/dedup_policy.py`:
   ```python
   from datetime import timedelta
   from typing import Mapping

   DEDUP_TTL: Mapping[str, timedelta | None] = {
       "bills_due_today": timedelta(days=1),
       "low_balance": timedelta(days=30),
       "overdue_unpaid": timedelta(days=7),
       "invoice_above_average": timedelta(days=30),
       "category_over_average": timedelta(days=30),
       "idle_personal_spending": timedelta(days=7),
       "new_subscription": None,
       "subscription_overlimit": timedelta(days=30),
       "installment_freed_next": None,
       "surplus_streak": timedelta(days=30),
       "commitment_ending": None,
       "invoice_closed": None,
   }
   DEFAULT_DEDUP_TTL = timedelta(days=1)
   ```
2. Estender `polaris/alerts/repository.py::AlertHistoryRepository`:
   ```python
   def filter_new(
       self,
       triggers: list[AlertTrigger],
       *,
       now: datetime | None = None,
       dedup_window: timedelta | None = None,
   ) -> list[AlertTrigger]:
       if not triggers:
           return []
       effective_now = now or datetime.now(UTC)
       keys = [(t.alert_id, t.dedup_key) for t in triggers]
       rows = self._session.scalars(
           select(AlertHistoryModel).where(
               tuple_(AlertHistoryModel.alert_id, AlertHistoryModel.dedup_key).in_(keys)
           )
       ).all()
       seen = {(r.alert_id, r.dedup_key): r for r in rows}
       kept: list[AlertTrigger] = []
       for t in triggers:
           row = seen.get((t.alert_id, t.dedup_key))
           if row is None or row.notified_at is None:
               kept.append(t)
               continue
           ttl = dedup_window if dedup_window is not None else _resolve_ttl(t.alert_id)
           if ttl is None:
               continue  # infinite — already notified, skip
           notified_at_aware = _ensure_utc(row.notified_at)
           if effective_now - notified_at_aware > ttl:
               kept.append(t)
       logger.debug(
           "alert_history.filter_new triggers={} kept={}", len(triggers), len(kept)
       )
       return kept

   def persist_pending(
       self, triggers: list[AlertTrigger], *, triggered_at: datetime
   ) -> None: ...

   def persist_with_notified_at(
       self,
       triggers: list[AlertTrigger],
       *,
       triggered_at: datetime,
       notified_at: datetime | None,
   ) -> None: ...

   def mark_notified(
       self, triggers: list[AlertTrigger], *, notified_at: datetime
   ) -> None: ...
   ```
3. Helper privado `_resolve_ttl(alert_id) -> timedelta | None`:
   ```python
   def _resolve_ttl(alert_id: str) -> timedelta | None:
       if alert_id not in DEDUP_TTL:
           logger.warning("alert_history: unknown alert_id={} using default TTL", alert_id)
           return DEFAULT_DEDUP_TTL
       return DEDUP_TTL[alert_id]
   ```
4. Helper privado `_ensure_utc(dt: datetime) -> datetime` — trata SQLite naive datetimes como UTC. (Pattern documentado em notes.md — TZ normalisation.)
5. `persist_pending`:
   - Constrói `values = [{"id": str(uuid4()), "alert_id": t.alert_id, "dedup_key": t.dedup_key, "payload": t.payload, "triggered_at": triggered_at, "notified_at": None} for t in triggers]`.
   - `upsert(self._session, AlertHistoryModel, conflict_columns=("alert_id","dedup_key"), values=values, update_columns=("payload","triggered_at"))` — preserva `notified_at` em conflito.
6. `persist_with_notified_at`:
   - Mesmo, mas `notified_at` no values; `update_columns=("payload","triggered_at","notified_at")`.
7. `mark_notified`:
   - Loop por trigger: `row = self._session.execute(select(AlertHistoryModel).where(alert_id == t.alert_id, dedup_key == t.dedup_key)).scalar_one_or_none()`. Se `None` → `logger.warning`; senão `row.notified_at = notified_at`.
8. Em `polaris/alerts/__init__.py` re-exportar `AlertHistoryRepository`.
9. Rodar `.venv/bin/pytest tests/integration/alerts/test_alert_history_dedup.py -v` — verde, **exceto** `test_dispatcher_uses_real_filter` (depende do Grupo 3).

**Convenções:**

- SQLAlchemy 2.x (`select`, `tuple_`, `Mapped`).
- `Decimal`/`datetime` UTC-aware (notes.md).
- `loguru` debug/warning; sem PII.
- Sem docstrings triviais.

---

### Grupo 3 — Patch no `AlertDispatcher` (feature 49) (one agent, model: haiku)

**Tarefa:** Substituir o stub `_filter_new_passthrough` pela chamada real.

1. Em `polaris/alerts/domain/services/dispatcher.py` (criado pela feature 49), localizar:
   ```python
   # TODO(feature 52): replace with real filter
   new = self._filter_new_passthrough(triggers)
   ```
   Substituir por:
   ```python
   new = self._history.filter_new(triggers, now=now)
   ```
2. Garantir que `self._history` no construtor é `AlertHistoryRepository(session)` quando o argumento for `None`. (Já está spec'd na feature 49 — esta feature 52 só remove o stub.)
3. No final do pipeline `run`, substituir o `# TODO` de `persist_only` por:
   ```python
   self._history.persist_with_notified_at(
       new, triggered_at=now, notified_at=notified
   )
   ```
   Onde `notified` é `now` em sucesso ou `None` em falha de `send_message` ou `chat_id is None`.
4. Remover método privado `_filter_new_passthrough` se ainda existir.
5. Rodar `.venv/bin/pytest tests/integration/alerts -v` — todos verdes (incluindo `test_dispatcher_uses_real_filter`).
6. Rodar `.venv/bin/pytest -q` — sem regressão.
7. `ruff format . && ruff check --fix --unsafe-fixes --select F401,I .`
8. `ruff check polaris/alerts tests/integration/alerts` — zero erros.

---

## Condição de Conclusão

- Todos os critérios de aceitação em `spec.md` satisfeitos.
- `pytest tests/integration/alerts -v` verde.
- `pytest -q` sem regressão.
- Stub `_filter_new_passthrough` removido do dispatcher.
- `ruff check` zero erros.
- Atualizar `.specs/state.md`: feature 52 status `concluida`.
