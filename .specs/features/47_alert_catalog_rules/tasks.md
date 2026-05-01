# Tasks — Feature 47: alert_catalog_rules

## Antes de Começar

Ler antes de escrever qualquer código:

- `CLAUDE.md` — convenções gerais. Ler especificamente:
  - "Layout interno de uma slice (DDD)" e "Slice DDD incremental — não cerimonialize" — `domain/services/` é onde mora regra cross-entidade pura. As 12 regras vivem em `polaris/alerts/domain/services/catalog_rules/`.
  - "Camadas — controller / service / domain / repository" — regra é **domain service** (Python puro, recebe `Session` mas usa só queries existentes via repositories de outras slices). Service da slice (`AlertCatalogService`) é **application service** que orquestra o catálogo.
  - "Convenções de código" — Pydantic v2, SQLAlchemy 2.x, sem comentários óbvios, código em inglês.
- `.specs/features/47_alert_catalog_rules/spec.md` — contrato e critérios.
- `.specs/prd.md` §5.4.1 (linhas 336–351), §5.4.2 (352–382), §5.4.3 (383–408).
- `.specs/schema.md` — `alert_config`, `alert_history`, e tabelas-fonte (`fixed_expense_entry`, `bank_transaction`, `credit_card_invoice`, `credit_card_purchase`, `fixed_expense_template`, `long_term_commitment`).
- `polaris/alerts/domain/catalog.py` — `ALERT_CATALOG` já existe; cada `AlertCatalogEntry` define `alert_id`/`thresholds_schema`. **Não duplicar lógica do catálogo aqui.**
- `polaris/alerts/domain/alert_config.py` — entidade `AlertConfig` com `update_threshold(...)`.
- `polaris/alerts/repository.py` — `AlertConfigRepository.list_all_known()`.
- `polaris/alerts/service.py` — `AlertConfigService` existente; **não substituir**, criar `AlertCatalogService` (nova classe no mesmo arquivo `service.py` — segue o padrão da feature 37 / 46 que já coexistem).
- `polaris/expenses/repository.py` — `BankTransactionRepository.total_balance_until`, `aggregate_outflows_by_month_and_category`, `outflows_after_day_in_month`; `FixedExpenseEntryRepository.list_for_reference_month`, `find_unpaid_in_month`, `list_by_month`. **Reusar — não duplicar SQL.**
- `polaris/cards/repository.py` — `InvoiceRepository.list_by_filter`, `CreditCardPurchaseRepository.list_active`/`list_by_card`, `CreditCardRepository.list_all`. Reusar.
- `polaris/forecasts/service.py` — `ForecastsService.list_active_commitments` (consumível por `commitment_ending`).
- `polaris/db/enums.py` — `TransactionCategory` (categorias de lazer/personal usadas em `idle_personal_spending`), `FixedExpenseKind` (`subscription`).
- `tests/integration/conftest.py` — `integration_db_session` fixture já preparada com Alembic upgrade head + env vars.
- `.specs/notes.md` — seções "Padrões reutilizáveis" e "Edge Cases Conhecidos". Especialmente: dedup com hora-zero (`coerce_datetime`), `outflows_after_day_in_month` é SQLite-specific, `list_all_known` graceful (a regra usa `list_all_known` indiretamente via service).

---

## Plano de Execução

3 grupos. **TDD aplica** (12 regras determinísticas + agregador é toda lógica testável).

- **Grupo 1 (sequencial):** testes (uma fixture de DB por regra + teste do dispatcher). **Pausa para aprovação.**
- **Grupo 2 (paralelo, 3 sub-grupos):** implementação das 12 regras divididas em 3 lotes paralelos.
- **Grupo 3 (sequencial após 2):** `AlertCatalogService.evaluate` + ajustes de export + lint.

---

### Grupo 1 — Testes (one agent)

**Tarefa:** Escrever testes antes da implementação para todas as 12 regras + dispatcher.

1. Criar `tests/integration/alerts/__init__.py` se não existir.
2. Criar `tests/integration/alerts/test_catalog_rules.py` com:
   - Fixture local `_seed_alert_config(session)` que insere `AlertConfig` para todos os 12 alertas com defaults do `ALERT_CATALOG` (usar `AlertConfigService.bootstrap_defaults` direto).
   - 1 classe ou seção por regra. Cada uma:
     - **Não dispara** quando estado está abaixo do limiar (afirma `[]`).
     - **Dispara** com `dedup_key` exato e payload contendo todas as chaves listadas no spec.
   - Para `subscription_overlimit`: teste extra `today.day == 2` → não dispara mesmo com count ≥ threshold; `today.day == 1` → dispara.
   - Para `category_over_average` e `invoice_above_average`: caso de "menos de 3 meses de histórico" → pula sem disparar.
3. Criar `tests/integration/alerts/test_evaluate_dispatch.py` com:
   - `test_evaluate_returns_only_enabled`: 2 alertas enabled + 1 disabled; assert apenas os 2 produziram triggers.
   - `test_evaluate_aggregates_in_catalog_order`: triggers retornados seguem a ordem de `ALERT_CATALOG`.
   - `test_evaluate_logs_and_continues_on_rule_error`: monkeypatch uma regra para `raise RuntimeError` e afirma que outras regras ainda produzem; afirma `ERROR` no log via sink loguru-buf.
   - `test_evaluate_reads_thresholds_from_db`: setar threshold custom (ex.: `min_balance: 1000`) via `AlertConfigService.update_threshold`; afirma que regra usa o novo valor (estado projetado < 1000 dispara, mesmo com saldo > 0).
4. Cada teste usa `integration_db_session` fixture e popula tabelas via `session.add` + `session.commit()` antes de chamar a regra. Seguir o padrão `populate_db` que commita antes do `yield` (notes.md).
5. **Não criar testes de feature 48/49/52** — apenas regras + dispatcher.
6. Rodar `.venv/bin/pytest tests/integration/alerts/test_catalog_rules.py tests/integration/alerts/test_evaluate_dispatch.py -v`. Esperado: **vermelho** (módulos ainda não existem).

**Convenções obrigatórias:**

- Código em inglês. Pydantic v2 só onde houver IO estruturado (não há aqui — tudo é dataclass).
- LLM **nunca** é chamado nos testes (não há LLM nesta feature).
- Logs via `loguru`; capturar via `logger.add(buf, ...)` se for asseverar log.

**Parar após criar os testes. Não implementar a lógica de produção. Aguardar aprovação do usuário.**

---

### Grupo 2 — Implementação das 12 regras (3 subagents em paralelo)

Disparar 3 subagents em **paralelo** (single message com 3 `Agent` calls). Cada um implementa 4 regras + arquivo de testes próprio para ele já existe (Grupo 1).

#### Grupo 2A — `cashflow` + `recurring` (subagente 1, model: sonnet)

**Arquivos a criar:**
- `polaris/alerts/domain/services/__init__.py` (vazio).
- `polaris/alerts/domain/services/triggers.py` — `@dataclass(frozen=True) class AlertTrigger`.
- `polaris/alerts/domain/services/rules.py` — base `class AlertRule(ABC)` com `alert_id: str` (class var) e `evaluate(session, *, config, today) -> list[AlertTrigger]` abstrato. Registry `_RULES: dict[str, AlertRule]` populado por `register(rule)` chamado em side-effect dos arquivos de regra.
- `polaris/alerts/domain/services/catalog_rules/__init__.py` — importa todos os módulos `low_balance`, `overdue_unpaid`, ..., `invoice_closed` para popular `_RULES` no import.
- `polaris/alerts/domain/services/catalog_rules/low_balance.py` — `LowBalanceRule`. Calcula saldo projetado fim do mês (reusar `BankTransactionRepository.total_balance_until` + `FixedExpenseEntryRepository.list_for_reference_month` + parcelas a vencer via `InvoiceRepository.list_drafts_due_between`). Compara com `config.thresholds["min_balance"]`. `dedup_key = reference_month`.
- `polaris/alerts/domain/services/catalog_rules/overdue_unpaid.py` — `OverdueUnpaidRule`. Lista entries com `due_date < today AND paid = false` em janela de 90 dias passados; 1 trigger por entry; `dedup_key = entry_id`.
- `polaris/alerts/domain/services/catalog_rules/bills_due_today.py` — `BillsDueTodayRule`. `due_date == today AND paid = false`; 1 trigger por entry; `dedup_key = f"{today.isoformat()}:{entry_id}"`.
- `polaris/alerts/domain/services/catalog_rules/installment_freed_next.py` — `InstallmentFreedNextRule`. `credit_card_purchase` com `last_installment_month == reference_month_of(today) AND installments_total > 1`. `dedup_key = purchase_id`. Resolve `card_nickname` via `CreditCardRepository.find_by_id`.

**Convenções obrigatórias:**

- Código em inglês. SQLAlchemy 2.x style (`select(...)`, `session.scalars(...).all()`).
- Reusar repositories existentes (não escrever query SQL crua nesta feature; se faltar método em outro repo, **adicionar** um método novo no repo certo, com testes mínimos no arquivo de testes daquele repo).
- `from __future__ import annotations` no topo.
- `Decimal` para valores monetários (nunca `float`); serializar como `str` no payload JSON.
- Datas no payload em ISO format (`date.isoformat()`).
- Sem docstrings triviais. Sem comentários explicando o óbvio.
- `loguru` se logar (sem `print`).
- LLM **não é chamado** nesta feature.

#### Grupo 2B — `spending` + `subscription` (subagente 2, model: sonnet)

**Arquivos a criar:**
- `polaris/alerts/domain/services/catalog_rules/invoice_above_average.py` — `InvoiceAboveAverageRule`. Para cada `credit_card`, busca fatura mês corrente (`reference_month == reference_month_of(today)`) e médias dos últimos 3 meses fechados (`status='closed'`). Pula cartões com < 3 históricos. Threshold `pct_above_avg_3m` (int, %). Trigger por cartão estourando.
- `polaris/alerts/domain/services/catalog_rules/category_over_average.py` — `CategoryOverAverageRule`. Reusa `BankTransactionRepository.aggregate_outflows_by_month_and_category` em janela de 4 meses passados → calcula média por categoria nos últimos 3 + total MTD do mês corrente (limita até `today`). Threshold `pct_of_avg_3m` (int, % — ex.: 100 = igual à média).
- `polaris/alerts/domain/services/catalog_rules/idle_personal_spending.py` — `IdlePersonalSpendingRule`. Soma `bank_transaction.value` (negativos == saídas) em categorias `personal_care`, `leisure`, `entertainment` (consultar `polaris/db/enums.py::TransactionCategory` — usar enum, não string mágica) nas últimas `weeks` semanas. Dispara se total == 0. Single trigger; `dedup_key = today.isoformat()`.
- `polaris/alerts/domain/services/catalog_rules/new_subscription.py` — `NewSubscriptionRule`. Lista `fixed_expense_template.kind == FixedExpenseKind.subscription` com `created_at >= start_of_month_of(today)` UNION `credit_card_purchase` com `subscription_subcategory IS NOT NULL` e `purchase_date >= start_of_month_of(today)`. 1 trigger por id; `dedup_key = id` (precisar refletir que depois feature 52 dedupa cross-execução).
- `polaris/alerts/domain/services/catalog_rules/subscription_overlimit.py` — `SubscriptionOverlimitRule`. **Filtra `today.day != 1` retornando `[]` imediatamente.** UNION agrega por `subscription_subcategory` e dispara quando `count >= max_per_subcategory`. `dedup_key = f"{reference_month_of(today)}:{subcategory}"`.

**Convenções:** mesmas do Grupo 2A.

#### Grupo 2C — `summary` + remanescentes (subagente 3, model: sonnet)

**Arquivos a criar:**
- `polaris/alerts/domain/services/catalog_rules/surplus_streak.py` — `SurplusStreakRule`. Para os últimos `months` meses fechados, calcula `surplus = entradas - saídas` por mês. Dispara se todos > 0. Reusa `BankTransactionRepository.aggregate_outflows_by_month_and_category` agregando todos categorias e somando `value` (entradas + saídas com sinal).
- `polaris/alerts/domain/services/catalog_rules/commitment_ending.py` — `CommitmentEndingRule`. Lista `long_term_commitment` ativos (template ainda `active=true` ou commitment `end_date IS NOT NULL`) com `end_date BETWEEN today AND today + months_ahead months` (usar `dateutil.relativedelta`). 1 trigger por commitment; `dedup_key = commitment_id`.
- `polaris/alerts/domain/services/catalog_rules/invoice_closed.py` — `InvoiceClosedRule`. Lista `credit_card_invoice` com `status = 'closed' AND closing_date == today`. 1 trigger por fatura; `dedup_key = invoice_id`. Resolve `card_nickname` via `CreditCardRepository`.
- `polaris/alerts/domain/services/_date_utils.py` — helpers privados ao módulo: `reference_month_of(today: date) -> str` (`YYYY-MM`), `start_of_month_of(today) -> date`, `next_reference_month(reference_month) -> str`. **Não inventar lógica nova** — se já existe utilitário equivalente em `polaris/expenses/_dates.py`, reusar (importar).

**Convenções:** mesmas do Grupo 2A.

---

### Grupo 3 — Service `evaluate` + exports (one agent, sequencial após Grupo 2)

**Tarefa:** Implementar `AlertCatalogService` e ajustar exports.

1. Em `polaris/alerts/service.py`, adicionar:
   ```python
   from polaris.alerts.domain.services.rules import _RULES
   from polaris.alerts.domain.services.triggers import AlertTrigger

   class AlertCatalogService:
       def __init__(self, session: Session) -> None:
           self._session = session

       def evaluate(self, today: date) -> list[AlertTrigger]:
           configs = {c.alert_id: c for c in AlertConfigRepository(self._session).list_all_known()}
           triggers: list[AlertTrigger] = []
           for entry in ALERT_CATALOG:
               cfg = configs.get(entry.alert_id)
               if cfg is None or not cfg.enabled:
                   continue
               rule = _RULES.get(entry.alert_id)
               if rule is None:
                   logger.warning("alert_rule missing for alert_id={}", entry.alert_id)
                   continue
               try:
                   triggers.extend(rule.evaluate(self._session, config=cfg, today=today))
               except Exception:
                   logger.exception("alert_rule failed alert_id={}", entry.alert_id)
           return triggers
   ```
2. Em `polaris/alerts/__init__.py`, re-exportar:
   ```python
   from polaris.alerts.domain.services.triggers import AlertTrigger
   from polaris.alerts.service import AlertCatalogService, AlertConfigService
   __all__ = [..., "AlertCatalogService", "AlertTrigger"]
   ```
3. Garantir que `polaris/alerts/domain/services/catalog_rules/__init__.py` é importado em `polaris/alerts/__init__.py` (ou em `service.py`) para popular `_RULES` antes de qualquer `evaluate`.
4. Rodar `.venv/bin/pytest tests/integration/alerts -v` — todos verdes.
5. Rodar `.venv/bin/pytest -q` — sem regressão na suíte global.
6. Rodar `.venv/bin/ruff format . && .venv/bin/ruff check --fix --unsafe-fixes --select F401,I .` (via Step 7.5 do `/build-feature`).
7. Rodar `.venv/bin/ruff check polaris/alerts tests/integration/alerts` — zero erros.

---

## Condição de Conclusão

- Todos os critérios de aceitação em `spec.md` satisfeitos.
- `pytest tests/integration/alerts -v` verde.
- `pytest -q` (suíte completa) sem regressão.
- `ruff check polaris/alerts tests/integration/alerts` zero erros.
- Atualizar `.specs/state.md`: feature 47 status `concluida`.
