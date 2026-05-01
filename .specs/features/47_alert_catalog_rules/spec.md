# Feature 47 — alert_catalog_rules

## Objetivo

Implementar a **fase determinística** dos 12 alertas do catálogo ([PRD §5.4.2](../../prd.md#542-catálogo-de-alertas)): regras SQL que avaliam o estado do banco a cada janela do scheduler e produzem `(alert_id, dedup_key, payload)` para cada alerta que dispara. **Sem LLM**, **sem envio ao usuário** — esta feature só decide *se* há alerta e *o que* o alerta diz em forma estruturada. O formatter LLM (feature 48) e o dispatcher Telegram + `alert_history` (features 49/52) consomem o output desta. As regras lêem `alert_config` para descobrir `enabled` e `thresholds` por alerta — alertas desabilitados são ignorados; thresholds ajustados pelo usuário valem na próxima execução.

Destrava: feature 48 (formatter), feature 49 (jobs 08h/20h chamam o catálogo), feature 52 (dedup/history).

---

## Referência nos Specs

- prd.md: §5.4.1 (Arquitetura baseada em jobs agendados — fase 1: queries SQL avaliam regras objetivas), §5.4.2 (Catálogo de alertas — 12 regras), §5.4.3 (Configuração pelo usuário — defaults e thresholds editáveis)
- schema.md: `alert_config` (lê `enabled`/`thresholds`), `alert_history` (consumida por feature 52, mas a regra produz o `dedup_key`); tabelas-fonte: `fixed_expense_entry`, `bank_transaction`, `credit_card_invoice`, `credit_card_purchase`, `fixed_expense_template`, `long_term_commitment`
- tools.md: nenhuma tool implementada
- use_cases.md: §7 (catálogo: 12 itens marcados — esta feature implementa as **regras**, não o disparo)

---

## Arquivos Envolvidos

**Criar:**

- `polaris/alerts/domain/services/__init__.py` — vazio.
- `polaris/alerts/domain/services/rules.py` — base `AlertRule` (dataclass abstrata) e o registry `ALERT_RULES: dict[str, AlertRule]`. Cada regra é uma classe que implementa `evaluate(session, *, config: AlertConfig, today: date) -> list[AlertTrigger]`. Importação do módulo popula o registry (1 instância por `alert_id` do catálogo).
- `polaris/alerts/domain/services/triggers.py` — `@dataclass(frozen=True) class AlertTrigger(alert_id: str, dedup_key: str, payload: dict[str, Any])`. Value object retornado pelas regras.
- `polaris/alerts/domain/services/catalog_rules/__init__.py` — vazio (module side-effect importa todas as regras do diretório).
- `polaris/alerts/domain/services/catalog_rules/low_balance.py` — `LowBalanceRule` (saldo projetado fim do mês < `min_balance`).
- `polaris/alerts/domain/services/catalog_rules/overdue_unpaid.py` — `OverdueUnpaidRule` (`fixed_expense_entry.due_date < today AND paid = false`).
- `polaris/alerts/domain/services/catalog_rules/invoice_above_average.py` — `InvoiceAboveAverageRule` (fatura mês corrente > média 3 meses × `1 + pct_above_avg_3m/100`).
- `polaris/alerts/domain/services/catalog_rules/category_over_average.py` — `CategoryOverAverageRule` (gasto acumulado por categoria no mês corrente > média 3 meses × `pct_of_avg_3m/100`).
- `polaris/alerts/domain/services/catalog_rules/idle_personal_spending.py` — `IdlePersonalSpendingRule` (`bank_transaction` em categorias de lazer/personal nas últimas N semanas == 0).
- `polaris/alerts/domain/services/catalog_rules/new_subscription.py` — `NewSubscriptionRule` (recurring detectada no mês corrente; dedup por `alert_history` fica exclusivamente na feature 52).
- `polaris/alerts/domain/services/catalog_rules/subscription_overlimit.py` — `SubscriptionOverlimitRule` (UNION `fixed_expense_template` ∪ `credit_card_purchase` por `subscription_subcategory` com count ≥ `max_per_subcategory`; só roda quando `today.day == 1`).
- `polaris/alerts/domain/services/catalog_rules/installment_freed_next.py` — `InstallmentFreedNextRule` (`credit_card_purchase.last_installment_month == reference_month_of(today)`).
- `polaris/alerts/domain/services/catalog_rules/surplus_streak.py` — `SurplusStreakRule` (saldo final dos últimos N meses > 0 consecutivos).
- `polaris/alerts/domain/services/catalog_rules/commitment_ending.py` — `CommitmentEndingRule` (`long_term_commitment.end_date BETWEEN today AND today + months_ahead months`).
- `polaris/alerts/domain/services/catalog_rules/bills_due_today.py` — `BillsDueTodayRule` (`fixed_expense_entry.due_date == today AND paid = false`).
- `polaris/alerts/domain/services/catalog_rules/invoice_closed.py` — `InvoiceClosedRule` (`credit_card_invoice.status == 'closed' AND closing_date == today` — emparelhado com a transição feita pela feature 50, mas a regra só lê o estado).
- `polaris/alerts/service.py::AlertCatalogService.evaluate(today: date) -> list[AlertTrigger]` — método novo no service existente (ou nova classe `AlertCatalogService` no mesmo arquivo): lê `AlertConfigRepository.list_all_known()`, filtra por `enabled=True`, despacha cada regra ativa, agrega resultados e retorna lista plana.
- `tests/unit/alerts/test_catalog_rules.py` — 1 teste por regra com fixtures de DB pequenos via `integration_db_session`. *(Mover para `tests/integration/alerts/` se exigir DB real — preferido pela convenção do projeto.)*
- `tests/integration/alerts/test_catalog_rules.py` — testes de integração para cada regra com `integration_db_session`.
- `tests/integration/alerts/test_evaluate_dispatch.py` — `evaluate(today)` agrega múltiplas regras e respeita `enabled=False`.

**Modificar:**

- `polaris/alerts/__init__.py` — re-exportar `AlertCatalogService`, `AlertTrigger`, `ALERT_RULES`.

---

## Critérios de Aceitação

**Contrato de saída:**

- [ ] Cada regra retorna `list[AlertTrigger]` (lista vazia quando não dispara). `AlertTrigger` é frozen dataclass com `alert_id: str`, `dedup_key: str`, `payload: dict[str, Any]`.
- [ ] `dedup_key` é determinístico para o mesmo evento; reprocessar a mesma janela com mesma DB produz exatamente o mesmo `dedup_key`. Convenções por regra:
  - `low_balance`: `f"{reference_month}"` (ex.: `"2026-04"`)
  - `overdue_unpaid`: `f"{entry_id}"` (uma linha por entry vencida)
  - `invoice_above_average`: `f"{reference_month}:{card_id}"`
  - `category_over_average`: `f"{reference_month}:{category}"`
  - `idle_personal_spending`: `f"{today.isoformat()}"` (1 disparo por dia)
  - `new_subscription`: `f"{template_id_or_purchase_id}"`
  - `subscription_overlimit`: `f"{reference_month}:{subcategory}"`
  - `installment_freed_next`: `f"{purchase_id}"`
  - `surplus_streak`: `f"{reference_month}"` (mês corrente)
  - `commitment_ending`: `f"{commitment_id}"`
  - `bills_due_today`: `f"{today.isoformat()}:{entry_id}"`
  - `invoice_closed`: `f"{invoice_id}"`
- [ ] `payload` contém **todos** os valores pré-computados que o formatter LLM (feature 48) precisa para construir a mensagem amigável: nomes (`description`, `nickname`), valores monetários (`Decimal` serializado como `str` no JSON), datas (ISO format), IDs internos referenciados. Sem cálculo no formatter.
- [ ] Nenhuma regra abre/fecha `Session`; todas recebem `Session` por argumento. Service abre uma sessão, passa para todas as regras.
- [ ] `AlertCatalogService.evaluate(today)` lê `alert_config` uma vez no início, despacha apenas as regras com `enabled=True`, agrega trigger lists em ordem fixa do catálogo. Erro em uma regra é logado (`logger.exception`) e não aborta as demais; regra com erro contribui com `[]`.

**Regras determinísticas — comportamento por alerta:**

- [ ] **`low_balance`** dispara se `total_balance_until(end_of_reference_month) + soma_entradas_previstas_até_fim_do_mês - soma_saídas_previstas_até_fim_do_mês < thresholds.min_balance`. Reusa `BankTransactionRepository.total_balance_until` + `FixedExpenseEntryRepository.list_for_reference_month` + parcelas a vencer (`credit_card_invoice` `closed`+`due_date <= end_of_month`). Payload: `{ "reference_month": str, "projected_balance": str(Decimal), "min_balance": str(Decimal) }`.
- [ ] **`overdue_unpaid`** itera `find_unpaid_in_month` (e meses anteriores se necessário) — emite 1 trigger por entry com `due_date < today AND paid = false`. Payload por trigger: `{ "entry_id", "description", "due_date", "value", "days_overdue" }`.
- [ ] **`invoice_above_average`** calcula `total_value` da fatura do mês corrente por cartão e compara com média dos últimos 3 meses fechados. Pula cartões sem 3 faturas anteriores. Limiar: `current > avg * (1 + pct_above_avg_3m/100)`. Payload: `{ "card_id", "card_nickname", "reference_month", "current_total", "avg_3m", "pct_diff" }`.
- [ ] **`category_over_average`** usa `BankTransactionRepository.aggregate_outflows_by_month_and_category` em janela de 4 meses; pra cada categoria com 3 meses de histórico, dispara se gasto acumulado MTD > `avg * pct_of_avg_3m/100`. Payload: `{ "category", "reference_month", "current", "avg_3m", "pct_of_avg" }`.
- [ ] **`idle_personal_spending`** soma `bank_transaction` em categorias `personal_care`/`leisure` nas últimas `weeks` semanas; dispara se total == 0. Payload: `{ "weeks", "since": iso_date }`. (Categorias exatas: ver `polaris/db/enums.py::TransactionCategory`.)
- [ ] **`new_subscription`** lista `fixed_expense_template.kind == 'subscription'` ou `credit_card_purchase.subscription_subcategory IS NOT NULL` criados no mês corrente. A regra não consulta `alert_history`; ela emite 1 trigger por id e deixa o dedup cross-execução para a feature 52. Payload: `{ "source": "template"|"purchase", "id", "description", "subcategory" }`.
- [ ] **`subscription_overlimit`** **só executa** quando `today.day == 1` (defensivo — o cron 49 também filtra). UNION query agregando por `subscription_subcategory` (template + purchase) e disparando quando `count >= max_per_subcategory`. Payload por subcategoria estourada: `{ "subcategory", "count", "max_per_subcategory", "items": [{"id","description"}] }`.
- [ ] **`installment_freed_next`** itera `credit_card_purchase.last_installment_month == reference_month_of(today)` com `installments_total > 1`. Payload: `{ "purchase_id", "description", "monthly_value", "freed_from_month": next_month_str, "card_nickname" }`.
- [ ] **`surplus_streak`** calcula saldo de fechamento dos últimos `months` meses; dispara se todos > 0. Payload: `{ "months", "monthly_surpluses": [{"reference_month","surplus"}], "average_surplus" }`.
- [ ] **`commitment_ending`** lista `long_term_commitment` ativos com `end_date BETWEEN today AND today + months_ahead months`. Payload: `{ "commitment_id", "description", "end_date", "monthly_value" }`.
- [ ] **`bills_due_today`** lista `fixed_expense_entry` com `due_date == today AND paid = false`. Payload por entry: `{ "entry_id", "description", "value", "due_date" }`.
- [ ] **`invoice_closed`** lista `credit_card_invoice.status == 'closed' AND closing_date == today`. Payload: `{ "invoice_id", "card_id", "card_nickname", "reference_month", "closing_date", "due_date", "total_value" }`.

**Configuração:**

- [ ] Regra com `alert_config.enabled = false` **não** é avaliada (zero queries pra essa regra).
- [ ] Mudança de threshold via `AlertConfigService.update_threshold` é refletida na **próxima** execução de `evaluate` — leitura do config é feita no início de cada `evaluate`, não cacheada module-wide. (Evitar quebrar o pattern do PRD §5.4.3 / schema.md "scheduler nunca usa defaults hardcoded em runtime".)

**Service / dispatch:**

- [ ] `AlertCatalogService(session).evaluate(today=date.today()) -> list[AlertTrigger]` retorna lista flat na ordem do catálogo `ALERT_CATALOG`.
- [ ] Service não persiste em `alert_history` (responsabilidade da feature 52); só retorna triggers.
- [ ] Service não chama LLM (a fase 2 é feature 48).
- [ ] Falha numa regra é logada via `logger.exception("alert_rule failed alert_id={}", alert_id)` e **não** propaga; outras regras continuam. (Salva o usuário de não receber alerta nenhum por bug numa regra isolada.)

**Determinismo:**

- [ ] Duas chamadas consecutivas de `evaluate(today)` com mesmo DB produzem o mesmo `list[AlertTrigger]` (ordem inclusive). Ordem dentro de uma regra que retorna múltiplos triggers: **estável** por chave natural (entry_id, purchase_id, etc. ASC).

**Testes:**

- [ ] Cada regra tem ≥ 1 teste de integração com fixture de DB que: (a) configura estado de DB, (b) chama `rule.evaluate(session, config=..., today=...)`, (c) afirma `list[AlertTrigger]` exato (alert_id, dedup_key, campos do payload).
- [ ] Teste por regra de "boundary" (estado a 1 unidade do limiar — não dispara) e "above threshold" (dispara). Para `subscription_overlimit`, teste do filtro `day == 1` (não dispara em `day=2`).
- [ ] `test_evaluate_dispatch.py`: setup com 2 regras enabled + 1 disabled; afirma que apenas as 2 enabled produziram triggers; falha simulada (mock raise) numa regra → loga ERROR + outras continuam.
- [ ] `test_evaluate_dispatch.py`: ordem de saída segue ordem de `ALERT_CATALOG`.
- [ ] LLM não é chamado em nenhum teste (`respx.mock(assert_all_called=False)` / sem outbound).

---

## Fora do Escopo

- **Formatter LLM** (transformar payloads em mensagem natural): feature 48.
- **Persistência em `alert_history` + dedup `(alert_id, dedup_key)`**: feature 52.
- **Envio ao Telegram**: feature 49 (jobs 08h/20h compõem `evaluate` + formatter + history + send).
- **Fechamento de fatura** (`draft → closed`): feature 50.
- **Cleanup de sessões expiradas**: feature 51.
- **Catálogo de novos alertas**: cada novo alerta é uma migration em `alert_config` + entrada em `ALERT_CATALOG` + nova regra em `catalog_rules/`. Esta feature não introduz alertas novos.
