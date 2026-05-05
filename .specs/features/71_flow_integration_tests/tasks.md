# Tasks — Feature 71: flow_integration_tests

## Antes de Começar

Leia antes de escrever qualquer linha:

- `.specs/features/71_flow_integration_tests/spec.md`
- `CLAUDE.md` — convenções de teste
- `.specs/prd.md` [§7.6.2 Regra do fluxo fechado](../../prd.md#762-regra-do-fluxo-fechado)
- `.specs/prd.md` [§9 Fluxos / Casos de uso](../../prd.md#9-fluxos--casos-de-uso) — cada subseção (§9.1 a §9.8) tem detalhes do fluxo (~20 linhas cada)
- `.specs/schema.md` — colunas e tabelas tocadas em cada fluxo (referência cruzada com cada § do §9)
- `.specs/tools.md` — contratos das tools envolvidas em §9.3, §9.6, §9.7
- `tests/_helpers/` (feature 70) — `mock_structured_output`, `mock_get_llm`, `mock_telegram_send`, `seed_llm_usage`. **Esta feature depende da 70 estar `concluida`.**
- `tests/integration/conftest.py` — fixtures `integration_db_session`, `cli_db`
- Testes existentes auditáveis (lista no spec) — ler antes de criar duplicatas:
  - `tests/integration/ingestion/test_parser_*.py`
  - `tests/integration/conversation/test_orchestrator_*.py`
  - `tests/integration/scheduler/test_morning_evening_jobs.py`
  - `tests/integration/tools/`
- `.specs/notes.md` — Padrões reutilizáveis (em particular "Mock LLM em testes de agente", "Fixture `populate_db`")

Não ler:

- Spec/tasks de 70/72/73/74 — outras features de Bloco 1.9; independentes.
- `.specs/notes.md` § "Decisões de Implementação (cross-feature)" — a menos que durante auditoria você descubra que algum fluxo depende dela.

---

## Plano de Execução

TDD aplica de forma peculiar: os testes **são** o entregável. Não há código de produção a desenvolver. **Três grupos**, todos podem rodar em paralelo após a auditoria do Grupo 1:

- **Grupo 1 — auditoria** (sequencial primeiro): faz a varredura, popula `_flow_coverage.md`, identifica gaps. **Pausa para revisão do mapa de cobertura** antes de escrever testes novos.
- **Grupo 2 — flows §9.1, §9.2, §9.5** (paralelo, após Grupo 1): testes de ingestão (planilha, fatura, extrato) + job 08h.
- **Grupo 3 — flows §9.3, §9.6, §9.7, §9.8** (paralelo, após Grupo 1): testes conversacionais + áudio.

§9.4 não tem grupo aqui — coberto pela feature 72.

---

### Grupo 1 — Auditoria + mapa de cobertura (um agente)

**Tarefa:** auditar testes existentes, produzir `tests/integration/_flow_coverage.md` listando cobertura atual por fluxo, identificar gaps explícitos.

1. Para cada § do PRD §9 (1 a 8):
   - Listar arquivo + nome de função de teste que cobre o fluxo, se existir.
   - Confirmar via leitura do teste se ele cobre `caminho feliz + estado persistido` conforme o § do PRD.
   - Marcar `OK` (sem gap), `PARCIAL` (cobre mas falta cenário X), ou `FALTANDO`.

2. Produzir `tests/integration/_flow_coverage.md` no formato:

   ```markdown
   # Flow Coverage Matrix — PRD §9

   > Mapa explícito de qual integration test cobre cada fluxo. Mantenha em sync ao adicionar fluxos novos.

   | § PRD | Fluxo                          | Test canônico                                                          | Status   | Notas |
   | ----- | ------------------------------ | ---------------------------------------------------------------------- | -------- | ----- |
   | §9.1  | Onboarding planilha            | tests/integration/flows/test_flow_9_1_onboarding_spreadsheet.py        | OK       | …     |
   | §9.2a | Ingestão fatura                | tests/integration/flows/test_flow_9_2_invoice_ingestion.py             | OK       | …     |
   | …     | …                              | …                                                                      | …        | …     |
   ```

3. **Pausa para revisão.** Apresentar o mapa ao usuário e perguntar:

   ```
   Auditoria completa. Coberturas atuais e gaps:
   - §9.1: <status>
   - §9.2: <status>
   ...
   Prosseguir para Grupo 2 e Grupo 3 com os testes faltando?
   ```

   Aguardar `approved` antes de seguir.

---

### Grupo 2 — Testes de ingestão + job 08h (um agente, paralelo com Grupo 3)

**Tarefa:** criar os arquivos de flow tests para §9.1, §9.2 (a e b), §9.5 que estiverem marcados como FALTANDO ou PARCIAL.

1. `tests/integration/flows/__init__.py` (vazio).

2. `tests/integration/flows/test_flow_9_1_onboarding_spreadsheet.py`:
   - Setup: `integration_db_session` + `cli_db` quando boot path do bot é envolvido (use `cli_db` se o teste invoca handler do bot que abre própria sessão).
   - Test `test_onboarding_first_upload_populates_template`:
     - Mock `polaris.ingestion.parser_spreadsheet.structured_output` via `mock_structured_output(...)` retornando lista pydantic com 3 gastos fixos.
     - Mock `polaris.ingestion.file_classifier.structured_output` com retorno `kind=spreadsheet`.
     - Mock `polaris.bot.gateway.send_message` com `mock_telegram_send`.
     - Invocar `bot.file_handler.handle_file(update_mock_with_xlsx)` ou diretamente `IngestionService.ingest_spreadsheet(...)` (preferência pelo segundo se cobrir o fluxo).
     - Assert: `select(FixedExpenseTemplateModel).count() == 3`; `select(IngestionLogModel).count() == 1`.
   - Test `test_onboarding_parser_failure_records_failed_log`: parser levanta; `ingestion_log` ganha row com `validation_status = failed`.

3. `tests/integration/flows/test_flow_9_2_invoice_ingestion.py`:
   - Test `test_invoice_pdf_parses_matches_persists`:
     - Mock parser_invoice + classifier; gerar fixture com 2 linhas (1 nova, 1 que matcha purchase existente).
     - Assert `credit_card_purchase` ganha 1 nova linha; `credit_card_invoice_line` ganha 2 linhas; `ingestion_log` 1 row.
   - Test `test_statement_csv_marks_fixed_expense_paid`:
     - Pré-popular `fixed_expense_entry` em aberto via fixture.
     - Mock parser_statement retornando 1 transação que casa com a entry (description match + value match).
     - Assert: `fixed_expense_entry.paid_at IS NOT NULL` após ingestão.

4. `tests/integration/flows/test_flow_9_5_morning_job.py`:
   - Test `test_morning_job_emits_alerts_and_dedups`:
     - Pré-popular `fixed_expense_entry` vencendo nos próximos 3 dias.
     - Mock `bot.send_message` via `mock_telegram_send`.
     - Mock `alert_formatter` LLM (se enabled) via `mock_structured_output`.
     - Invocar `polaris.scheduler.jobs.morning_evening.run_morning_job()` direto.
     - Assert: `alert_history` ganhou row com `dedup_key`; `mock_telegram_send.call_count >= 1`.
     - Re-invocar mesmo job; assert: `alert_history` count inalterado (dedup); `mock_telegram_send` não foi chamado de novo (já notificado).

5. Convenções:
   - Uso de helpers de feature 70 obrigatório.
   - Sem `respx.mock()` direto — `structured_output` é o ponto de mock canônico.
   - Sem `Update` real do `python-telegram-bot` quando o teste pode invocar o service direto (preferência por raso conforme PRD §7.6.4).

---

### Grupo 3 — Testes conversacionais + áudio (um agente, paralelo com Grupo 2)

**Tarefa:** criar flows §9.3, §9.6, §9.7, §9.8.

1. `tests/integration/flows/test_flow_9_3_simple_query.py`:
   - Test `test_query_about_alerts_invokes_tool_and_replies`:
     - Pré-popular `alert_config` (já vem por bootstrap migration; idempotente).
     - Mock orchestrator LLM: 2 turnos via `mock_get_llm`/`mock_structured_output`:
       - turno 1: dispatcher classifica grupo `alerts`.
       - turno 2: LLM com tools faz tool_call `list_alerts(active_only=True)`.
     - Invocar `polaris.conversation.service.handle_text_message(user_id=..., text="quais alertas ativos?")` direto.
     - Mock `bot.send_message` capturando resposta.
     - Assert: `mock_telegram_send` chamado com texto contendo nome de pelo menos 1 alerta ativo.

2. `tests/integration/flows/test_flow_9_6_mark_paid.py`:
   - Test `test_mark_paid_updates_entry_via_tool`:
     - Pré-popular `fixed_expense_entry` em aberto: aluguel, R$ 1800.
     - Mock orchestrator: 2 turnos (dispatcher → grupo `expenses`; LLM faz `mark_expense_paid(entry_id=...)`).
     - Invocar service; assert: `fixed_expense_entry.paid_at IS NOT NULL` na linha; `mock_telegram_send` chamado com `"Marcado"` ou similar.

3. `tests/integration/flows/test_flow_9_7_correct_category.py`:
   - Test `test_correct_category_updates_purchase_and_cache`:
     - Pré-popular `credit_card_purchase` com `category="other"` e descrição "Uber Trip".
     - Mock orchestrator: dispatcher → `analysis` ou tool de correção (verificar tools.md); LLM faz `correct_transaction_category(source_type="purchase", source_id=..., new_category="transport")`.
     - Assert: linha tem `category = "transport"`; `transaction_category_cache` ganha row com `source = user_correction` e descrição normalizada.

4. `tests/integration/flows/test_flow_9_8_audio_input.py`:
   - Test `test_voice_message_transcribes_and_routes_as_text`:
     - Mock `polaris.audio.transcriber.Transcriber.transcribe` retornando `Transcription(text="paguei o aluguel", confidence=0.9)`.
     - Mock orchestrator (mesmo padrão do §9.6).
     - Pré-popular entry pra match.
     - Invocar `polaris.bot.voice_handler.handle_voice(update_with_voice)` ou service análogo.
     - Assert: STT mock foi chamado; orchestrator recebeu o texto transcrito; `fixed_expense_entry.paid_at IS NOT NULL`.

5. Convenções: idem Grupo 2.

---

## Condição de Conclusão

- Todos os critérios de aceitação do `spec.md` satisfeitos.
- `tests/integration/_flow_coverage.md` existe e tem 8 entradas (uma por §9.x).
- `pytest tests/integration/flows/ -v` passa.
- `pytest` (suíte completa) passa, sem regressão.
- `ruff check polaris tests` passa.
- Atualizar `.specs/state.md`: setar `71_flow_integration_tests` para `concluida`.
- Em `.specs/notes.md`, anotar **apenas se** durante a auditoria descobrir bug em produção (caso raro). Caso contrário, **não escrever**.
