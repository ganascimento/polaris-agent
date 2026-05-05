# Feature 71 — flow_integration_tests

## Objetivo

Garantir cobertura de **integration test ponta-a-ponta** para os 8 fluxos de PRD §9, materializando a "regra do fluxo fechado" ([§7.6.2](../../prd.md#762-regra-do-fluxo-fechado)): "Não há fluxo pronto sem integration test." A maior parte do código de cada fluxo já existe (Bloco 1.1 a 1.8); a maior parte dos testes per-feature também. Esta feature **audita** o que existe, **identifica gaps** e **adiciona o que falta** para que cada um dos 8 fluxos tenha pelo menos 1 integration test cobrindo o caminho feliz e os principais erros.

A feature entrega **uma matriz formal**:

| § PRD | Fluxo                                                  | Status atual                                                         | Ação |
| ----- | ------------------------------------------------------ | -------------------------------------------------------------------- | ---- |
| §9.1  | Onboarding inicial — primeiro upload da planilha       | tests/integration/ingestion/test_parser_spreadsheet.py + bot tests   | Auditar; adicionar test ponta-a-ponta `bot file → parser → persist → resposta` se faltar |
| §9.2  | Ingestão recorrente — fatura ou extrato               | tests/integration/ingestion/test_parser_invoice.py + statement       | Auditar; cobrir o pipeline `parse → match → confirmation → persist` |
| §9.3  | Pergunta cotidiana — consulta direta sem debate        | tests/integration/conversation/test_orchestrator_*.py                | Auditar; garantir 1 teste com mock de tool group + resposta formatada |
| §9.4  | Avaliação de compra — debate multi-agente              | tests/integration/debate/test_round_*.py + test_debate_graph.py      | Coberto pela feature 72 (matriz dedicada) |
| §9.5  | Job proativo das 08h — alertas matinais                | tests/integration/scheduler/test_morning_evening_jobs.py             | Auditar — provavelmente OK |
| §9.6  | Marcar pagamento via chat — comando conversacional     | tests/integration/tools/test_tools_expenses.py + orchestrator        | Auditar; teste ponta-a-ponta `chat → tool dispatcher → mark_paid → resposta` |
| §9.7  | Correção de classificação — feedback loop              | tests/integration/tools/test_correct_transaction_category.py + classification | Auditar; teste ponta-a-ponta `chat → tool → cache atualizado com source=user_correction` |
| §9.8  | Entrada por áudio — voz em vez de texto                | tests/unit/bot/test_voice_handler.py + tests/integration/conversation/test_orchestrator_audio_confirmation.py | Auditar; teste ponta-a-ponta `voice → STT → orquestrador → resposta` (com `faster-whisper` mockado) |

A feature **não** é greenfield — é gap-fill. Para cada fluxo, o agente:

1. Audita os testes existentes que cobrem o fluxo.
2. Documenta no resultado da feature qual arquivo/teste específico cobre cada § do PRD §9.
3. Adiciona **somente o que falta** para cobrir caminho feliz + 1 erro principal.

A entrega final inclui um arquivo `tests/integration/_flow_coverage.md` (1 página) listando o teste canônico por fluxo — referência viva pra futuras manutenções.

Destrava: feature 74 (CI) — porque a regra de fluxo fechado é a precondição para considerar Bloco 1.9 completo.

---

## Referência nos Specs

- CLAUDE.md:
  - "Convenções de código / Testes" — Integration: SQLite efêmero + LLM mockado via `respx` strict mode
  - "Estrutura de pastas / tests/" — layout existente
- prd.md:
  - [§7.6.2 Regra do fluxo fechado](../../prd.md#762-regra-do-fluxo-fechado) — premissa
  - [§9 Fluxos / Casos de uso](../../prd.md#9-fluxos--casos-de-uso) — os 8 cenários canônicos
  - [§9.1](../../prd.md#91-onboarding-inicial--primeiro-upload-da-planilha) (linhas 1377–1395) até [§9.8](../../prd.md#98-entrada-por-áudio--voz-em-vez-de-texto) (linhas 1515–1530)
- schema.md: tabelas tocadas em cada fluxo (cada § lista "Estado persistido")
- tools.md: tools invocadas em cada fluxo conversacional (§9.3, §9.6, §9.7)
- use_cases.md: §1-§8 (cobrem em narrativa o mesmo conjunto de cenários)

---

## Arquivos Envolvidos

**Auditar (não modificar a menos que falte cobertura):**

- `tests/integration/ingestion/test_parser_spreadsheet.py` — §9.1
- `tests/integration/bot/test_file_handler.py` — §9.1, §9.2
- `tests/integration/ingestion/test_parser_invoice.py` — §9.2
- `tests/integration/ingestion/test_parser_statement.py` — §9.2
- `tests/integration/cards/test_apply_invoice_parse.py` — §9.2
- `tests/integration/conversation/test_orchestrator_routes.py` — §9.3, §9.6, §9.7
- `tests/integration/conversation/test_orchestrator_smoke.py` — §9.3
- `tests/integration/conversation/test_orchestrator_confirmation.py` — §9.6, §9.7
- `tests/integration/conversation/test_orchestrator_audio_confirmation.py` — §9.8
- `tests/integration/scheduler/test_morning_evening_jobs.py` — §9.5
- `tests/integration/tools/test_tools_expenses.py` — §9.6
- `tests/integration/tools/test_correct_transaction_category.py` — §9.7
- `tests/unit/bot/test_voice_handler.py` — §9.8

**Criar (gap-fill — somente se a auditoria mostrar ausência):**

- `tests/integration/flows/__init__.py`.
- `tests/integration/flows/test_flow_9_1_onboarding_spreadsheet.py` — ponta-a-ponta caminho feliz: simulate file upload → file_classifier → parser_spreadsheet → bootstrap path (template vazio) → user confirmation → população em massa de `fixed_expense_template`. LLM mockado.
- `tests/integration/flows/test_flow_9_2_invoice_ingestion.py` — caminho feliz: file upload → file_classifier → parser_invoice → matching → user confirmation → persist em `credit_card_purchase` + `credit_card_invoice_line`.
- `tests/integration/flows/test_flow_9_3_simple_query.py` — pergunta "quais alertas ativos?" → orquestrador → tool_loader_dispatcher classifica grupo `alerts` → invoca tool → resposta formatada (i18n).
- `tests/integration/flows/test_flow_9_5_morning_job.py` — scheduler tick → catalog rules → alert_history dedup → bot.send_message capturado.
- `tests/integration/flows/test_flow_9_6_mark_paid.py` — "Paguei o aluguel" → orchestrator → tool dispatcher (group=expenses) → `mark_expense_paid` → `fixed_expense_entry.paid_at` atualizado → resposta confirmando.
- `tests/integration/flows/test_flow_9_7_correct_category.py` — "Mude pra alimentação" → orchestrator → tool `correct_transaction_category` → categoria atualizada + entrada em `transaction_category_cache` com `source = user_correction`.
- `tests/integration/flows/test_flow_9_8_audio_input.py` — voice payload → faster-whisper mocked → text injetado no orchestrator → fluxo §9.6 underlying (marcar pagamento via voz, smoke).
- `tests/integration/_flow_coverage.md` — matriz documentação que mapeia cada § → arquivo/teste canônico.

**Modificar (mínimo):**

- Possivelmente nenhum arquivo de produção. Se a auditoria revelar bug em integração, abrir bug separado (não corrigir em escopo desta feature).

---

## Critérios de Aceitação

**Auditoria documentada**

- [ ] `tests/integration/_flow_coverage.md` existe e mapeia explicitamente cada `§9.1` a `§9.8` para 1+ arquivo de teste com nome de função canônico.
- [ ] Cada entrada da tabela cita: arquivo, função-teste, e quais tabelas/efeitos colaterais são verificados (aderência ao "Estado persistido" de cada §).

**Cobertura por fluxo**

- [ ] **§9.1 — Onboarding planilha**: ao menos 1 integration test cobre `file upload (caminho feliz CSV/XLSX) → parser → persist em fixed_expense_template (N linhas) → resposta`. LLM mockado via `mock_structured_output(...)` da feature 70. Verifica que `ingestion_log` ganhou 1 row e `fixed_expense_template` foi populado.
- [ ] **§9.2 — Ingestão recorrente fatura**: ao menos 1 integration test cobre `upload PDF fatura → classifier identifica como fatura → parser_invoice → match contra credit_card_purchase → persist em credit_card_invoice_line`. Verifica `ingestion_log` + `credit_card_invoice_line` populados; LLM mockado.
- [ ] **§9.2 — Ingestão recorrente extrato**: ao menos 1 integration test cobre `upload extrato → parser_statement → matching contra fixed_expense_entry → marca paid_at` (um teste cobre extrato com 1 linha que casa com 1 entry em aberto).
- [ ] **§9.3 — Pergunta cotidiana**: ao menos 1 integration test cobre `mensagem "quais alertas ativos?" → orquestrador → tool_loader_dispatcher classifica grupo alerts → list_alerts → resposta natural`. Tool resolve via DB real; orchestrator + dispatch LLMs mockados.
- [ ] **§9.4 — Debate**: coberto pela feature 72; não duplicar aqui. Apenas listar referência no `_flow_coverage.md`.
- [ ] **§9.5 — Job 08h**: ao menos 1 integration test cobre `scheduler tick (job invocado direto) → catalog rules detectam alerta → alert_history insere com dedup_key → bot.send_message capturado` (`mock_telegram_send`). Re-run idempotente: segundo tick não duplica linha.
- [ ] **§9.6 — Marcar pagamento via chat**: ao menos 1 integration test cobre `string de mensagem → orquestrador → tool dispatch → mark_expense_paid → fixed_expense_entry.paid_at IS NOT NULL`. LLMs mockados.
- [ ] **§9.7 — Correção de classificação**: ao menos 1 integration test cobre `mensagem "isso é transporte" → tool correct_transaction_category → linha tem nova categoria + cache populado com source=user_correction`. LLMs mockados.
- [ ] **§9.8 — Áudio**: ao menos 1 integration test cobre `voice payload → STT mocked retorna texto → orquestrador trata como mensagem normal (delegar a §9.6 ou §9.3 underlying)`. faster-whisper mockado; orchestrator LLMs mockados.

**Convenções obrigatórias**

- [ ] Todos os novos testes ficam em `tests/integration/flows/`.
- [ ] LLMs **sempre** mockados via helpers de feature 70 (`mock_structured_output`, `mock_get_llm`).
- [ ] STT (faster-whisper) mockado via `monkeypatch.setattr` no `Transcriber.transcribe`.
- [ ] Telegram `send_message` mockado via `mock_telegram_send`.
- [ ] DB sempre real, efêmero (`integration_db_session` ou `cli_db` conforme escopo).
- [ ] Cada teste cobre **1 caminho feliz + 1 caminho de erro principal** (ex.: parser fail, tool retorna fail, dispatch sem grupo válido).
- [ ] Rodar `pytest tests/integration/flows/ -v` passa todos os testes adicionados.
- [ ] `pytest` (suíte completa) passa sem regressão.

**Entrega**

- [ ] PR fecha com:
  - matriz de auditoria em `_flow_coverage.md`,
  - novos testes `tests/integration/flows/test_flow_9_*.py`,
  - mensagem de commit listando explicitamente quais § do PRD §9 ganharam cobertura nesta feature vs. quais já estavam cobertos.

---

## Fora do Escopo

- **Reescrever testes existentes que já cobrem o fluxo** — fora; auditoria pode notar, mas refactor fica para outro PR.
- **Cobertura de PRD §9.4 (debate)** — fora; coberta pela feature **72_debate_test_matrix**.
- **Testes de regressão visual / snapshot do output do bot** — fora; verificações são por substring + tipo.
- **Performance / latência** — fora; PRD §9 menciona deadline de 150s pro debate, mas timing fica fora dos integration tests (deadline tem teste dedicado em feature 65).
- **Cobertura de fluxos não listados em §9** — fora; outras combinações ficam para iterações futuras.
- **Correção de bugs encontrados na auditoria** — fora; abrir issue/PR separado.
- **End-to-end com bot real do Telegram** — fora; PRD §7.6.4 explicitamente endorsa "vá o quão raso for útil"; integration tests invocam handlers diretamente.
