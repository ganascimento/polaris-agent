# Feature 52 — alert_history_dedup

## Objetivo

Persistência e deduplicação dos alertas disparados pelo dispatcher (feature 49). Implementa o repository `AlertHistoryRepository` em cima da tabela `alert_history` (já no schema), expondo:

1. **`filter_new(triggers) -> list[AlertTrigger]`** — recebe a saída do `AlertCatalogService.evaluate` e devolve apenas os triggers cujo `(alert_id, dedup_key)` ainda **não** foi notificado. Triggers com `notified_at IS NULL` em execução anterior **passam de novo** (próxima janela tenta notificar de novo). Existência de linha com `notified_at IS NOT NULL` no histórico bloqueia a re-notificação dentro do TTL configurado por alerta.
2. **`persist_with_notified_at(triggers, *, notified_at)` / `persist_pending(triggers)`** — grava as linhas em `alert_history` via upsert na chave única `(alert_id, dedup_key)`. `notified_at` opcional permite registrar disparos não notificados (usuário não autorizado, falha de Telegram).

A unicidade `UNIQUE (alert_id, dedup_key)` ([schema.md](../../schema.md#chaves-únicas-constraints)) garante a invariante: **o mesmo evento não vira 2 linhas**. Tentativa de re-persistir com mesma chave cai no `on_conflict_do_update` (atualiza `payload` e `notified_at` quando provido).

Destrava: feature 49 deixa de usar o stub `_filter_new_passthrough` e passa a chamar `AlertHistoryRepository.filter_new` real, fechando o loop proativo de alertas com dedup correto.

---

## Referência nos Specs

- prd.md: §5.4.1 (linha 348 — "Persiste alertas disparados pra evitar repetição na próxima janela"), §9.5 (passo 6 — "Persiste alertas disparados pra evitar repetição na próxima janela")
- schema.md: `alert_history` (PK `id`, `alert_id`, `triggered_at`, `dedup_key`, `payload`, `notified_at`); UNIQUE `(alert_id, dedup_key)` (schema.md "chaves-únicas-constraints" linha 348); descrição "dedup entre execuções + auditoria" (linhas 236–250)
- tools.md: nenhuma tool implementada
- use_cases.md: §7 ("Persistência em `alert_history` com `dedup_key` (impede repetição entre janelas)")

---

## Arquivos Envolvidos

**Modificar:**

- `polaris/alerts/repository.py` — `AlertHistoryRepository` já existe (com `list_recent`); adicionar `filter_new`, `persist_pending`, `persist_with_notified_at`, `mark_notified`.
- `polaris/alerts/mapper.py` — `AlertHistoryMapper.to_values(trigger, *, triggered_at, notified_at)` (helper para construir dict de upsert a partir de `AlertTrigger`).
- `polaris/alerts/domain/services/dispatcher.py` (feature 49) — substituir o stub `_filter_new_passthrough` por chamada real ao `AlertHistoryRepository`. **Nota:** se a 49 já estiver `concluida` quando esta feature for executada, o build da 52 ajusta o dispatcher; caso contrário a 49 já consume o real desde o início.
- `polaris/alerts/__init__.py` — re-exportar `AlertHistoryRepository`.

**Criar:**

- `tests/integration/alerts/test_alert_history_dedup.py` — todos os critérios.

---

## Critérios de Aceitação

**`filter_new(triggers, *, dedup_window: timedelta | None = None) -> list[AlertTrigger]`:**

- [ ] Trigger com `(alert_id, dedup_key)` **inexistente** em `alert_history` → passa.
- [ ] Trigger com linha existente `notified_at IS NOT NULL` dentro da janela `dedup_window` → **filtrado** (não passa).
- [ ] Trigger com linha existente `notified_at IS NULL` (disparou mas falhou send anterior) → **passa** (próxima janela tenta notificar de novo).
- [ ] `dedup_window=None` (default) usa **TTL específico por alerta**:
  - `bills_due_today`: 1 dia (alerta diário; mesmo dia já notificado → silenciar até o dia seguinte).
  - `low_balance`, `invoice_above_average`, `category_over_average`, `surplus_streak`: 1 mês (a chave já contém `reference_month`; UNIQUE garante isso por mês, mas TTL alinha com semântica).
  - `subscription_overlimit`: 1 mês (PRD §5.4.2 explicita "no máximo 1x por mês").
  - `new_subscription`, `installment_freed_next`, `commitment_ending`, `invoice_closed`: TTL **infinito** (uma vez notificado, não notifica de novo — eventos únicos por entidade).
  - `overdue_unpaid`, `idle_personal_spending`: 7 dias (re-lembra após uma semana se ainda em vigor).
  - Defaults vivem em `polaris/alerts/domain/services/dedup_policy.py` (constante `DEDUP_TTL: dict[alert_id, timedelta | None]`, `None` = infinito).
- [ ] Lookup por `alert_id` é constante por trigger (1 query por chamada de `filter_new` — usar `IN (...)` sobre `(alert_id, dedup_key)` tuples).
- [ ] Função pura quanto à ordem: triggers retornados na **mesma ordem** da entrada (preservar ordem do catálogo da feature 47).

**`persist_pending(triggers, *, triggered_at: datetime) -> None`:**

- [ ] Persiste 1 linha por trigger via upsert na chave `(alert_id, dedup_key)`. `notified_at` fica `NULL`.
- [ ] Conflito (re-persistir mesmo `(alert_id, dedup_key)`) atualiza `payload` e `triggered_at`. **Não** sobrescreve `notified_at` se já estava setado (`update_columns=("payload","triggered_at")`).

**`persist_with_notified_at(triggers, *, triggered_at, notified_at) -> None`:**

- [ ] Persiste 1 linha por trigger; `notified_at` setado no valor passado.
- [ ] Conflito atualiza `payload`, `triggered_at`, `notified_at` (sobrescreve — caller já decidiu que está notificando agora).

**`mark_notified(triggers, *, notified_at) -> None`:**

- [ ] Atualiza `notified_at` de linhas existentes em `(alert_id, dedup_key)`. No-op se a linha não existe (logar `WARNING`).

**Modelo de upsert:**

- [ ] Usar helper `polaris.db.upsert.upsert` ([CLAUDE.md "Upsert é regra"]). Nunca `SELECT + INSERT/UPDATE`.
- [ ] `id: str` é UUID gerado por `uuid4()` na construção do trigger pra persist (caso de insert). Em update, preserva o `id` existente — `on_conflict_do_update` em SQLite **não** retorna `RETURNING id` por default; aceitável aqui (a tabela só tem `id` como surrogate; chave de negócio é `(alert_id, dedup_key)`).

**Integração com dispatcher (feature 49):**

- [ ] Em `polaris/alerts/domain/services/dispatcher.py`, substituir:
  ```python
  new = self._filter_new_passthrough(triggers)  # TODO(feature 52)
  ```
  por:
  ```python
  new = self._history.filter_new(triggers)
  ```
  E ao final do pipeline, chamar `self._history.persist_with_notified_at(new, triggered_at=now, notified_at=notified)` (onde `notified` é `now` em sucesso ou `None` em falha de send).
- [ ] O construtor do `AlertDispatcher` recebe `history: AlertHistoryRepository | None = None` (já especificado em 49); construído com `AlertHistoryRepository(session)` quando `None`.

**Dedup window — política:**

- [ ] `polaris/alerts/domain/services/dedup_policy.py` exporta `DEDUP_TTL: Mapping[str, timedelta | None]` cobrindo os 12 alertas (1 entrada por `alert_id`). Falta de entrada → log `WARNING` + comportamento default `timedelta(days=1)`.
- [ ] `filter_new` sem `dedup_window` lê do `DEDUP_TTL`. Com `dedup_window` explícito (override), usa esse valor para todos os triggers — útil em testes.

**Observabilidade:**

- [ ] `DEBUG`: `"alert_history.filter_new triggers={N} kept={M}"` por chamada (sem PII).
- [ ] `WARNING`: `"alert_history.mark_notified missing alert_id={} dedup_key={}"` se `mark_notified` não achar linha.

**Testes:**

- [ ] `test_filter_new_passes_unseen_trigger`: DB vazio + 1 trigger → retorna o trigger.
- [ ] `test_filter_new_blocks_seen_within_ttl`: pré-persiste linha com `notified_at = now - 30min`; chama `filter_new` com TTL 1 dia → trigger filtrado.
- [ ] `test_filter_new_passes_after_ttl`: linha com `notified_at = now - 8 dias`; TTL `overdue_unpaid` = 7 dias → trigger passa.
- [ ] `test_filter_new_passes_when_pending`: linha com `notified_at IS NULL` (disparou anterior mas não notificou) → trigger passa.
- [ ] `test_filter_new_preserves_order`: 3 triggers `[A, B, C]` em que `B` é filtrado → retorna `[A, C]`.
- [ ] `test_filter_new_uses_default_ttl_per_alert_id`: triggers com diferentes `alert_id` em janela curta — dispara conforme TTL (`bills_due_today` 1 dia, `installment_freed_next` infinito → segunda execução filtra mesmo após anos).
- [ ] `test_filter_new_with_explicit_window_overrides`: `dedup_window=timedelta(seconds=1)` aplica para todos.
- [ ] `test_persist_pending_creates_row`: `notified_at` fica `NULL` no DB.
- [ ] `test_persist_with_notified_at_creates_row`: `notified_at` setado.
- [ ] `test_persist_idempotent_on_conflict`: chama 2x com mesmo `(alert_id, dedup_key)`; afirma 1 linha no DB; `payload` da 2ª chamada vence; `notified_at` da 1ª preservada quando 2ª passa `notified_at=None` via `persist_pending`.
- [ ] `test_mark_notified_updates_existing`: insere linha pendente; chama `mark_notified`; assert `notified_at` setado.
- [ ] `test_mark_notified_logs_warning_for_missing`: chamada com trigger inexistente → log `WARNING`; sem exceção.
- [ ] `test_dispatcher_integration_uses_real_filter`: smoke E2E com `integration_db_session` — dispatcher (feature 49) consumindo `AlertHistoryRepository` real; primeira execução envia, segunda (em janela) filtra.

---

## Fora do Escopo

- **Retenção de `alert_history`** (purge de linhas antigas): pós-MVP. A tabela cresce devagar (12 alertas × ~daily); 1 ano = ~4k linhas. Não é problema imediato.
- **Notificação de erro de notificação reiterada** (alerta sobre alerta): pós-MVP.
- **Regras determinísticas**: feature 47.
- **Formatter LLM**: feature 48.
- **Job 08h/20h orquestração**: feature 49 (esta feature 52 só fornece o repository que ela consome).
- **Cleanup de sessão**: feature 51.
- **Multi-usuário**: chave `(alert_id, dedup_key)` não inclui `telegram_user_id` porque o sistema é single-user (PRD §1.3 / §7.5.7).
