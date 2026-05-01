# Tasks — Feature 48: alert_formatter_llm

## Antes de Começar

Ler antes de escrever qualquer código:

- `CLAUDE.md` — convenções gerais. Especificamente:
  - "LLM" — toda chamada via wrapper que checa budget gate, registra `llm_usage`, aplica retry de structured output.
  - "Pydantic v2 obrigatório" — schemas de structured output usam `BaseModel` + `field_validator(mode='before') @classmethod`.
  - "Logging" — `loguru` com redação; sem PII no log.
- `.specs/features/48_alert_formatter_llm/spec.md` — contrato e critérios.
- `.specs/features/47_alert_catalog_rules/spec.md` — saída de `AlertTrigger` que esta feature consome.
- `.specs/prd.md` §5.4.1 (336–351) e §9.5 (1460–1478).
- `polaris/llm/__init__.py` — `structured_output`, `BudgetExceededError`, `StructuredOutputError` (entry points).
- `polaris/llm/structured_output.py` — assinatura exata do wrapper (`structured_output(chat, schema, messages, *, function_role)`).
- `polaris/i18n/translator.py` — `translate(key, *, locale, **vars)` (ou similar — confirmar API exata antes de codar).
- `polaris/i18n/locales/pt-BR.json` — pattern dos namespaces existentes (ex.: `bot.session_expired`).
- `polaris/alerts/domain/services/triggers.py` — `AlertTrigger` (criado pela feature 47; depende-se dela).
- `polaris/config/settings.py` — onde adicionar `alert_formatter_enabled`.
- `tests/integration/llm/test_structured_output.py` — pattern de uso de `respx` strict + `MagicMock` de chat invocator.
- `.specs/notes.md` — seção "Padrões reutilizáveis" (Schema permissivo no LLM; Cache em memória); seção "Calibração em Uso" (snapshots de pricing).

---

## Plano de Execução

3 grupos. **TDD aplica.**

- **Grupo 1 (sequencial):** testes (fallback unit + LLM integration). **Pausa para aprovação.**
- **Grupo 2 (paralelo, 2 sub-grupos):** (A) fallback determinístico + i18n keys; (B) LLM service + schema Pydantic.
- **Grupo 3 (sequencial):** wire-up em `polaris/alerts/__init__.py`, ajuste em `Settings`, lint.

---

### Grupo 1 — Testes (one agent)

**Tarefa:** Escrever testes antes da implementação.

1. Criar `tests/unit/alerts/test_alert_formatter.py`:
   - Setup helper `_trigger(alert_id, payload)` que constrói `AlertTrigger` válido para cada `alert_id`.
   - 12 testes (1 por `alert_id`): fallback `pt-BR` produz string contendo todas as substrings esperadas (`description`, formatação Decimal/date).
   - `test_fallback_empty_returns_empty`: `triggers=[]` → `""`.
   - `test_fallback_locale_switch_changes_terms`: pt-BR contém "vencem hoje", en-US contém "due today" para `bills_due_today`.
   - `test_fallback_grouping_by_alert_id`: 2 triggers com mesmo `alert_id` agrupados; trigger de outro `alert_id` separado por linha em branco.
   - `test_fallback_missing_i18n_key_logs_and_continues`: monkeypatch i18n para `KeyError`; assert log `ERROR` + linha genérica `[alert_id] {payload}`.
2. Criar `tests/integration/alerts/test_alert_formatter_llm.py`:
   - Fixture `_mock_chat(side_effect)` no padrão de `tests/integration/llm/test_structured_output.py` — `MagicMock` com `with_structured_output` retornando runnable com `invoke` que aplica `side_effect`.
   - `test_format_calls_llm_when_enabled`: chat retorna `AlertFormatterOutput(message="Bom dia! Aluguel vence hoje.")` → assert resultado igual.
   - `test_format_disabled_uses_fallback`: `monkeypatch.setenv("ALERT_FORMATTER_ENABLED", "false") + get_settings.cache_clear()`; assert chat **não** invocado (`runnable.invoke.call_count == 0`); resultado é fallback.
   - `test_format_falls_back_on_schema_error`: mock que faz wrapper levantar `StructuredOutputError`; assert fallback retornado + log `WARNING reason=schema`.
   - `test_format_falls_back_on_budget`: mock raises `BudgetExceededError`; assert fallback + log `WARNING reason=budget`.
   - `test_format_logs_triggers_count_no_payload_content`: usar log sink buffer; assert `INFO` contém `triggers_count=N output_len=M`; **não** contém `description` dos payloads.
3. Não criar testes de `AlertCatalogService.evaluate` (feature 47) nem de envio ao Telegram (feature 49).
4. Rodar `.venv/bin/pytest tests/unit/alerts/test_alert_formatter.py tests/integration/alerts/test_alert_formatter_llm.py -v`. Esperado: **vermelho** (módulos ainda não existem).

**Convenções obrigatórias:**

- LLM **nunca** chamado de verdade (`respx` strict + `MagicMock` de chat). Nenhum teste pode passar sem mocks.
- Pydantic v2 (`@field_validator @classmethod`).
- Código em inglês.

**Parar após criar os testes. Aguardar aprovação do usuário.**

---

### Grupo 2 — Implementação (2 subagents em paralelo)

#### Grupo 2A — Fallback determinístico + i18n (subagente 1, model: haiku)

**Tarefa:** Implementar formatter sem LLM + popular i18n.

1. Criar `polaris/alerts/domain/services/_fallback_formatter.py`:
   ```python
   def format_triggers_fallback(
       triggers: list[AlertTrigger],
       *,
       locale: str,
       header: Literal["morning","evening","generic"] = "generic",
   ) -> str: ...
   ```
   Agrupa por `alert_id` preservando ordem original (estável). Para cada trigger, traduz `alerts.<alert_id>.line` com `payload` como kwargs. Falta de key → log `ERROR` + linha `[alert_id] payload_summary`. Cabeçalho `alerts.header.{header}`.
2. Helpers de formatação:
   - `_format_money(value: str|Decimal, locale) -> str` — pt-BR: `"R$ 1.500,00"`; en-US: `"$1,500.00"`. Reusar `polaris/i18n/format.py` se já existir.
   - `_format_date(date_str_iso: str, locale) -> str` — pt-BR: `"%d/%m"`; en-US: `"%m/%d"`.
3. Em `polaris/i18n/locales/pt-BR.json`, adicionar (preservando o formato JSON existente):
   - `alerts.header.morning`: `"Bom dia ☀️"`
   - `alerts.header.evening`: `"Boa noite 🌙"`
   - `alerts.header.generic`: `"Alertas:"`
   - `alerts.bills_due_today.line`: `"• {description} vence hoje — {value}"`
   - `alerts.overdue_unpaid.line`: `"• {description} venceu há {days_overdue} dia(s) — {value}"`
   - `alerts.low_balance.line`: `"• Saldo projetado em {reference_month}: {projected_balance} (mínimo: {min_balance})"`
   - `alerts.invoice_above_average.line`: `"• Fatura {card_nickname} de {reference_month}: {current_total} ({pct_diff}% acima da média)"`
   - `alerts.category_over_average.line`: `"• Gasto em {category} esse mês: {current} ({pct_of_avg}% da média)"`
   - `alerts.idle_personal_spending.line`: `"• Sem gastos com lazer há {weeks} semana(s)"`
   - `alerts.new_subscription.line`: `"• Nova assinatura detectada: {description}"`
   - `alerts.subscription_overlimit.line`: `"• {count} assinaturas em {subcategory} (limite: {max_per_subcategory})"`
   - `alerts.installment_freed_next.line`: `"• {description} termina esse mês — {monthly_value} liberam a partir de {freed_from_month}"`
   - `alerts.surplus_streak.line`: `"• Saldo positivo há {months} mês(es) — sobra média {average_surplus}"`
   - `alerts.commitment_ending.line`: `"• Compromisso {description} termina em {end_date}"`
   - `alerts.invoice_closed.line`: `"• Fatura {card_nickname} fechou hoje — {total_value} (vence {due_date})"`
4. Em `polaris/i18n/locales/en-US.json`, adicionar as mesmas keys traduzidas:
   - `alerts.header.morning`: `"Good morning ☀️"`
   - `alerts.header.evening`: `"Good evening 🌙"`
   - `alerts.bills_due_today.line`: `"• {description} due today — {value}"`
   - (etc — traduções diretas)
5. Rodar testes unitários do Grupo 1: `.venv/bin/pytest tests/unit/alerts/test_alert_formatter.py -v`. Verde.

**Convenções obrigatórias:** código em inglês; user-facing text via i18n.

#### Grupo 2B — LLM service + schema Pydantic (subagente 2, model: sonnet)

**Tarefa:** Implementar `AlertFormatterService` chamando LLM.

1. Criar `polaris/schemas/alert_formatter.py`:
   ```python
   from pydantic import BaseModel, ConfigDict, Field
   class AlertFormatterOutput(BaseModel):
       model_config = ConfigDict(extra="forbid")
       message: str = Field(..., min_length=1, max_length=2000)
   ```
2. Criar `polaris/alerts/domain/services/formatter.py`:
   ```python
   class AlertFormatterService:
       def __init__(self, session: Session | None = None) -> None: ...
       def format(
           self,
           triggers: list[AlertTrigger],
           *,
           locale: str,
           header: Literal["morning","evening","generic"] = "generic",
       ) -> str: ...
   ```
   Fluxo:
   - `if not triggers: return ""`.
   - `if not get_settings().alert_formatter_enabled: return _fallback(reason="disabled")` — log `WARNING reason=disabled` **só uma vez por boot** (cachear via `_warned_disabled` module-level bool); demais chamadas silenciosas.
   - Constrói `messages = [SystemMessage(...), HumanMessage(json.dumps([asdict(t) for t in triggers]))]`. System prompt hardcoded em inglês instruindo locale-aware natural Portuguese/English consolidation.
   - Chama `structured_output(chat, AlertFormatterOutput, messages, function_role="alert_formatter")`.
   - Sucesso → `logger.info("alert_formatter ok triggers_count={} output_len={}", len(triggers), len(out.message))` (sem payload). Retorna `out.message`.
   - `BudgetExceededError` → fallback com `reason="budget"`.
   - `StructuredOutputError` → fallback com `reason="schema"`.
   - `Exception` (qualquer outra) → fallback com `reason="unknown"` + `logger.exception`.
3. Lazy import de `polaris.llm` dentro do método `format` (não top-level) — preserva `polaris --version` em ambientes sem provider configurado.
4. Adicionar `function_role="alert_formatter"` ao enum/whitelist se houver registry. Ver `polaris/llm/usage_callback.py` se a string precisa ser registrada (notes.md indica "Schema permissivo no LLM" mas role values são livres).
5. Rodar testes integration do Grupo 1: `.venv/bin/pytest tests/integration/alerts/test_alert_formatter_llm.py -v`. Verde.

**Convenções obrigatórias:**

- Pydantic v2 (`ConfigDict`, `Field`, `@field_validator @classmethod`).
- Wrapper `structured_output` para **toda** chamada LLM. Nunca chamar provider direto.
- `loguru`; sem PII; sem `print`.
- Sem docstrings triviais.

---

### Grupo 3 — Wire-up e Settings (one agent, model: haiku)

**Tarefa:** Adicionar setting + exports.

1. Em `polaris/config/settings.py`, adicionar:
   ```python
   alert_formatter_enabled: bool = Field(
       default=True, validation_alias="ALERT_FORMATTER_ENABLED"
   )
   ```
   (Confirmar pattern de outros bool flags no arquivo — usar o mesmo.)
2. Em `polaris/alerts/__init__.py`:
   ```python
   from polaris.alerts.domain.services.formatter import AlertFormatterService
   ```
   E adicionar `"AlertFormatterService"` ao `__all__`.
3. Atualizar `.env.example` se houver — adicionar `# ALERT_FORMATTER_ENABLED=true`.
4. Rodar `.venv/bin/pytest tests/unit/alerts tests/integration/alerts -v` — verde.
5. Rodar `.venv/bin/pytest -q` — sem regressão.
6. `ruff format . && ruff check --fix --unsafe-fixes --select F401,I .`
7. `ruff check polaris/alerts polaris/schemas/alert_formatter.py tests/unit/alerts tests/integration/alerts` — zero erros.

---

## Condição de Conclusão

- Todos os critérios de aceitação em `spec.md` satisfeitos.
- `pytest tests/unit/alerts tests/integration/alerts -v` verde.
- `pytest -q` sem regressão.
- `ruff check` zero erros.
- Atualizar `.specs/state.md`: feature 48 status `concluida`.
