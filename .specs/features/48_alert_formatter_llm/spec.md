# Feature 48 — alert_formatter_llm

## Objetivo

Camada **opcional** que transforma a lista de `AlertTrigger` (output da feature 47) em uma única mensagem natural, amigável e consolidada para o Telegram. Recebe o batch de triggers de uma janela do scheduler (08h ou 20h), constrói um prompt com os payloads determinísticos, faz **1 chamada LLM** (não 1 por alerta) com structured output, e devolve a string final pronta para `send_message`. Se desabilitado por env (`ALERT_FORMATTER_ENABLED=false`) ou se o LLM falha (budget gate, schema retry exausto), faz **fallback** para um formatter determinístico em pt-BR/en-US via i18n com templates por `alert_id`. Custo do LLM é proporcional ao número de janelas que disparam alerta — não ao número de transações ([PRD §5.4.1](../../prd.md#541-arquitetura-baseada-em-jobs-agendados)).

Destrava: feature 49 (jobs 08h/20h compõem `AlertCatalogService.evaluate` → `AlertFormatterService.format` → `bot.send_message` → `AlertHistoryRepository.persist`).

---

## Referência nos Specs

- prd.md: §5.4.1 (Fase de LLM — só se disparou; agregação numa única notificação), §9.5 (Job proativo das 08h — passos 4 e 5: formatter LLM + send_message)
- schema.md: `llm_usage` (registra a chamada do formatter via wrapper)
- tools.md: nenhuma tool implementada
- use_cases.md: §7 ("Formatter LLM opcional pra texto natural amigável")

---

## Arquivos Envolvidos

**Criar:**

- `polaris/alerts/domain/services/formatter.py` — `AlertFormatterService` com método `format(triggers: list[AlertTrigger], *, locale: str, header: Literal["morning","evening","generic"] = "generic") -> str`. Lazy import de `polaris.llm` para preservar `polaris --version` em ambiente sem LLM key.
- `polaris/alerts/domain/services/_fallback_formatter.py` — `format_triggers_fallback(triggers, *, locale) -> str` puro (sem LLM). Usa templates i18n do tipo `"alerts.bills_due_today.line"` que cada `payload` preenche.
- `polaris/i18n/locales/pt-BR.json` (modificar) — adicionar `alerts.<alert_id>.line` para os 12 alertas + `alerts.header.morning` / `alerts.header.evening` / `alerts.header.generic`.
- `polaris/i18n/locales/en-US.json` (modificar) — mesmas chaves em inglês.
- `polaris/schemas/alert_formatter.py` — Pydantic v2 schema `AlertFormatterOutput(message: str)` para o `with_structured_output` (single field, descritivo).
- `tests/unit/alerts/test_alert_formatter.py` — fallback puro (sem LLM) por `alert_id`; locale switch.
- `tests/integration/alerts/test_alert_formatter_llm.py` — chamada LLM mockada via `respx` strict; fallback ao falhar; flag `ALERT_FORMATTER_ENABLED=false`.

**Modificar:**

- `polaris/config/settings.py` — adicionar `alert_formatter_enabled: bool = True` (env `ALERT_FORMATTER_ENABLED`).
- `polaris/alerts/__init__.py` — re-exportar `AlertFormatterService`.

---

## Critérios de Aceitação

**Contrato `format()`:**

- [ ] `AlertFormatterService(session=None).format(triggers, *, locale, header="generic")` retorna `str` único pronto para `bot.send_message` (1 mensagem consolidada — não 1 por trigger).
- [ ] `triggers == []` → retorna `""` (caller decide se manda nada). Não chama LLM.
- [ ] Quando `Settings.alert_formatter_enabled = False`, vai direto pro fallback determinístico — não chama LLM, não escreve linha em `llm_usage`.
- [ ] Quando habilitado, monta prompt com:
  - System prompt em inglês (PRD §5.6.4: prompts internos do LLM hardcoded em inglês), instruindo: "consolidate alerts into one friendly Telegram message in {locale}", lista os payloads como JSON.
  - Função objetivo: 1 mensagem curta (até ~600 chars), tom amigável, agrupa por categoria (`cashflow`, `spending`, `subscription`, `recurring`, `summary`).
  - Structured output: `AlertFormatterOutput(message: str)`.
- [ ] Chamada passa pelo wrapper `polaris.llm.structured_output` com `function_role="alert_formatter"` (já enumerado em schema.md `llm_usage.function_role`). Wrapper aplica budget gate e logging.
- [ ] **Falha do LLM** (`BudgetExceededError`, `StructuredOutputError`, qualquer `Exception` do wrapper) → fallback determinístico, log `WARNING` `"alert_formatter falling back: <reason>"`, retorna string fallback. Não propaga exceção para o caller (job 08h/20h).
- [ ] Locale `pt-BR` produz mensagem em português; `en-US` em inglês — checado por presença de termos canônicos das traduções em cada `alert_id`.

**Fallback determinístico:**

- [ ] `format_triggers_fallback(triggers, locale)` produz string com:
  - Cabeçalho via i18n key (`alerts.header.morning`, `alerts.header.evening` ou `alerts.header.generic`) conforme o parâmetro explícito `header`.
  - 1 linha por trigger usando `alerts.<alert_id>.line` com substituição `{description}`, `{value}`, `{due_date}`, etc. — os mesmos campos do `payload`.
  - Triggers do mesmo `alert_id` agrupados visualmente (linha em branco entre grupos).
- [ ] Cada um dos 12 `alert_id`s tem chave i18n correspondente nos dois locales. Falta de chave → log `ERROR` + linha de fallback genérico (`"[alert_id] {payload}"`) — não levanta.
- [ ] Decimal serializado como string com 2 casas (`f"{value:.2f}"`); date em formato local-friendly (`%d/%m` em pt-BR, `%m/%d` em en-US).

**Configuração:**

- [ ] `Settings.alert_formatter_enabled` (default `True`) controla se chama LLM. Override via env `ALERT_FORMATTER_ENABLED=false`.
- [ ] Mudança de env exige restart (consistente com convenção do projeto — `Settings` é cached).

**Observabilidade:**

- [ ] Sucesso do formatter LLM loga `INFO` com `triggers_count` e `output_len`. Não loga o conteúdo dos payloads (PII potencial — descrições de gastos).
- [ ] Fallback loga `WARNING` com `reason` (`disabled` | `budget` | `schema` | `unknown`).
- [ ] Wrapper já registra linha em `llm_usage` (sucesso ou falha). Esta feature **não** escreve em `llm_usage` direto.

**Testes:**

- [ ] Unit: fallback de cada um dos 12 `alert_id`s com payload realista produz uma linha contendo a descrição esperada (afirmar substring de cada campo). Tests **não** chamam LLM (sem `respx` necessário).
- [ ] Unit: `triggers == []` → retorna `""`.
- [ ] Unit: locale `pt-BR` vs `en-US` produz strings diferentes (afirmar termos canônicos: `"vencem hoje"` vs `"due today"`).
- [ ] Unit: Decimal/date formatting por locale (`R$ 1.500,00` em pt-BR, `$1500.00` em en-US — usar o que já tem em `polaris/i18n/`).
- [ ] Integration: `respx` strict mock retorna `AlertFormatterOutput(message="...")` válido; assert string igual.
- [ ] Integration: `respx` mock retorna schema inválido 3x → wrapper levanta `StructuredOutputError`; formatter cai no fallback; assert log `WARNING` com `reason=schema`.
- [ ] Integration: `ALERT_FORMATTER_ENABLED=false` → respx assert_all_called=False, e `assert_all_mocked=False` (LLM nunca chamado); output é fallback.
- [ ] Integration: `BudgetExceededError` simulado (mock direto do wrapper) → fallback; log `WARNING reason=budget`; CI nunca chama LLM real (respx strict).

---

## Fora do Escopo

- **Regras determinísticas** (geração de `AlertTrigger`): feature 47.
- **Envio ao Telegram**: feature 49 (job orquestra `evaluate` → `format` → `send_message` → `persist`).
- **Persistência em `alert_history`**: feature 52.
- **Customização de tom por usuário** (sem persona — só locale): pós-MVP.
- **Cache de mensagens formatadas entre janelas** (cada janela formata o que disparou): pós-MVP.
- **Tradução LLM-driven** (locale gerado em runtime por LLM em vez de templates): fora — i18n do MVP usa templates fixos (PRD §5.6.4 camadas 1+2).
