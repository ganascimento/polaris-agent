# Feature 25 — ingestion_inline_confirmation

## Objetivo

Entregar o **handler de upload de arquivos** no Telegram que cabeia o pipeline de ingestão (features 18-24) com **confirmação inline via botões** para todos os pontos onde o sistema precisa de input do usuário:

1. **Confirmação de classificação** ([§5.1.6](../../prd.md#516-classificação-e-roteamento-do-arquivo-recebido)): "Identifiquei isso como uma fatura do Nubank, mês 04/2026. Confirma?" — antes de persistir.
2. **Confirmação de bootstrap** ([§9.1](../../prd.md#91-onboarding-inicial--primeiro-upload-da-planilha)): "Identifiquei N gastos fixos, total mensal R$ X. Confirma?".
3. **Resolução de pending_questions** vindas do delta sync (feature 22), invoice matching (feature 23) e statement matching (feature 24): match ambíguo, cartão não detectado, banco não identificado.
4. **PdfImageError** (feature 18): mensagem amigável de rejeição.
5. **UnknownFileError** (feature 18): mensagem amigável + sugestão de reenvio.

A feature **integra a `conversation_session`** ([schema.md](../../schema.md#conversation_session)) usando `state = awaiting_file_classification` durante o passo 1 e `awaiting_confirmation` durante os demais. O `state_payload` carrega o contexto da pergunta pendente (path do arquivo temporário, hash do parse_result serializado, candidate IDs).

A coordenação acontece no handler do bot (`polaris/bot/handlers/file_handler.py`), que é o **controller** segundo CLAUDE.md (camadas) — abre transação, invoca services (`ExpensesService`, `CardsService`), comita ou rollback. Não é a feature de orquestração com LLM (essa é o bloco 1.4); aqui é uma máquina de estado **determinística** para fluxos de ingestão. Botões inline são produzidos pelo helper `inline_keyboard.py`; respostas de callback são processadas pelo `callback_handler.py`.

A feature **não** entrega:

- Orquestrador de turno LLM completo (tools, function calling) — bloco 1.4
- `conversation_session` + sliding window completos — feature 40
- Tradução pt-BR/en-US — feature 42 (mensagens hardcoded em pt-BR aqui; refatoração quando 42 chegar)

Destrava: completa o ciclo de ingestão (features 18-26 fechadas com este).

---

## Referência nos Specs

- CLAUDE.md: "Camadas — controller (`bot/`)"; "Transação / Unit of Work" (entrypoint comita)
- prd.md: [§5.1.6 Classificação e roteamento](../../prd.md#516-classificação-e-roteamento-do-arquivo-recebido) — confirmação ao usuário antes de persistir; [§5.6.3 Upload de arquivos via chat](../../prd.md#563-upload-de-arquivos-via-chat); [§5.6.5 Estado da conversa e continuidade](../../prd.md#565-estado-da-conversa-e-continuidade); [§9.1](../../prd.md#91-onboarding-inicial--primeiro-upload-da-planilha) e [§9.2](../../prd.md#92-ingestão-recorrente--fatura-ou-extrato-mensal) — fluxos
- schema.md: [`conversation_session`](../../schema.md#conversation_session) — estados `awaiting_file_classification`, `awaiting_confirmation`, `state_payload`, `state_updated_at`
- tools.md: — (fora; controller não usa function calling)
- use_cases.md: §3 ("Confirmação no chat de itens ambíguos (botões inline)", "Rejeição amigável de PDF-imagem", "Auto-detecção do cartão... fallback no chat", "Auto-identificação do banco no extrato; fallback no chat se não identificar")

---

## Arquivos Envolvidos

**Criar:**

- `polaris/bot/handlers/__init__.py` (se não existe)
- `polaris/bot/handlers/file_handler.py`:
  - `async def handle_document(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None` — ponto de entrada `MessageHandler(filters.Document.ALL, ...)`
  - Pipeline:
    1. Baixa arquivo via `file = await update.message.document.get_file(); await file.download_to_drive(tmp)`
    2. Chama `classify_file(...)`; tratamento de `PdfImageError`/`UnknownFileError`
    3. Conforme categoria: `parse_spreadsheet` / `parse_invoice` / `parse_statement`
    4. Persiste `ingestion_log` via feature 26 (placeholder `_log_ingestion`); recebe `ingestion_id`
    5. Aplica via service (`ExpensesService.apply_spreadsheet_delta` / `CardsService.apply_invoice_parse` / `ExpensesService.apply_statement_parse`)
    6. Se `pending_questions`: apresenta inline keyboard, persiste `conversation_session.state = awaiting_confirmation` + payload, **rollback** da transação (não persiste mudanças até confirmar)
    7. Se sem pending: apresenta resumo + botão "Confirmar" / "Cancelar"; estado `awaiting_confirmation`; **rollback** do service mantém pending; ao confirmar, **rerruna** a transação e comita
- `polaris/bot/handlers/callback_handler.py`:
  - `async def handle_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None` — ponto de entrada `CallbackQueryHandler`
  - Decodifica `callback_data`, dispatcha por kind (`confirm_classification`, `cancel_ingestion`, `resolve_match`, `register_new_card`, `confirm_bank`)
- `polaris/bot/handlers/inline_keyboard.py`:
  - `def confirm_classification_keyboard(...)` — 2 botões: ✅ Confirmar / ❌ Cancelar
  - `def correct_classification_keyboard(...)` — 1 botão por categoria possível + cancelar
  - `def select_card_keyboard(cards: list[CreditCard])` — 1 botão por cartão + "Cadastrar novo"
  - `def select_match_keyboard(candidates: list)` — 1 botão por candidato + "Criar novo"
  - `def select_bank_keyboard()` — 5-6 bancos canônicos + "Outro"
  - Todos os botões usam `callback_data` curto: `<kind>:<idempotency_token>:<choice_index>`. Token mapeado para o `state_payload` para evitar limites de 64 bytes do Telegram
- `polaris/bot/handlers/_payload.py`:
  - `def encode_pending_state(*, kind: Literal[...], step: str, ref_id: UUID, extra: dict) -> dict` — formato do `state_payload`
  - `def decode_pending_state(payload: dict) -> ...`
- `polaris/bot/handlers/_messages.py`:
  - Mensagens hardcoded em **pt-BR** (alinhado com a regra "logs em inglês, UX em pt-BR/en-US"). Refatorar para `polaris/i18n` na feature 42
- `polaris/conversation/__init__.py` (placeholder; feature 40 entrega):
  - `def get_or_create_session(session: Session, telegram_user_id: int) -> ConversationSessionRow` — wrapper mínimo
  - `def set_state(session, telegram_user_id, state, payload, updated_at) -> None`
  - `def reset_to_idle(session, telegram_user_id) -> None`
- `tests/integration/bot/test_file_handler.py`
- `tests/integration/bot/test_callback_handler.py`

**Modificar:**

- `polaris/bot/main.py` (ou onde o `Application` é montado) — registrar `MessageHandler(filters.Document.ALL, file_handler.handle_document)` e `CallbackQueryHandler(callback_handler.handle_callback)`. **Não modificar `Application.run_polling()`** (feature 07 já cabeia)
- `polaris/db/enums.py` — confirmar/adicionar `ConversationSessionState` enum com `idle | awaiting_debate_answer | awaiting_confirmation | awaiting_file_classification` (provavelmente já existe via feature 03)

---

## Critérios de Aceitação

**Pipeline file_handler**

- [ ] Recebe `Document` no Telegram; baixa para arquivo temporário (`tempfile.NamedTemporaryFile`) com `delete=False`; **deleta após processamento** (`finally`)
- [ ] Chama `classify_file(path=..., mime_type=update.message.document.mime_type, original_name=update.message.document.file_name)`
- [ ] `PdfImageError` → envia mensagem pt-BR exata do PRD §5.1.6 ("Recebi um PDF em formato de imagem. Por favor, envie a versão em texto..."); **sem** persistência; `state` permanece `idle`
- [ ] `UnknownFileError` → envia "Não consegui identificar esse arquivo. Esperava planilha de gastos, fatura de cartão ou extrato bancário."; **sem** persistência
- [ ] `BudgetExceededError` (de classify ou parser) → envia mensagem amigável (texto fixo: "Limite mensal de uso da IA atingido. Reset em DD/MM/YYYY.")
- [ ] Em sucesso de classify: envia mensagem "Identifiquei isso como **{categoria}**. Confirma para que eu processe?" + `confirm_classification_keyboard`. Estado: `awaiting_file_classification`
- [ ] **Persistência do arquivo**: copiar para diretório `${DATA_DIR}/uploads/{telegram_user_id}/{idempotency_token}{ext}` com permissão restrita; passar `path` no `state_payload` para o callback recuperar. **Limpeza**: cleanup job (feature 51) deletar uploads abandonados após TTL

**Confirmação de classificação**

- [ ] Usuário clica em ✅ Confirmar → `callback_handler` recupera `state_payload`, executa parser correspondente:
  - `fixed_expenses_spreadsheet` → `parse_spreadsheet` → `ExpensesService.apply_spreadsheet_delta`
  - `credit_card_invoice` → `parse_invoice` → `CardsService.apply_invoice_parse`
  - `bank_statement` → `parse_statement` → `ExpensesService.apply_statement_parse`
- [ ] Após `service.apply_*`: se `result.pending_questions`, **rollback** + estado `awaiting_confirmation` com payload referente à 1ª pending; envia botões correspondentes
- [ ] Se sem pending: comita; envia mensagem-resumo (ex.: "Importei 23 transações, 4 marcadas pagas, 0 duplicatas")
- [ ] Usuário clica em ❌ Cancelar → reset para `idle`; mensagem "Operação cancelada. Você pode reenviar quando quiser."

**Resolução de pending — invoice matching**

- [ ] `kind="card_not_found"`: mensagem "Identifiquei uma fatura mas não reconheci o cartão (final {last4}). Qual desses é o seu cartão?" + `select_card_keyboard(cards=all_active_cards)` + botão "Cadastrar novo cartão"
- [ ] Botão de cartão clicado → atualiza `parsed.header.last_four_digits` e re-aplica `apply_invoice_parse`. Persistência em transação nova (rerodando `apply`)
- [ ] "Cadastrar novo cartão" → estado `awaiting_text_input` com payload requerendo (`nickname`, `last_four`, `brand`); aguarda mensagem texto livre. **Esta sub-jornada fica fora do escopo** — emitir mensagem "Cadastro via chat ainda não implementado; por favor cadastre via CLI: `polaris cards add ...`"; **placeholder OK no MVP** (CLI ainda não tem `cards add`; documenta-se que esta UX precisa do bloco 1.4 + feature 35 `tools_cards`)
- [ ] `kind="card_ambiguous"`: análogo, lista os 2+ cartões
- [ ] `kind="ambiguous_match"`: "A linha '{description}' R$ {value} pode ser parcela de:" + `select_match_keyboard(candidates)` + "Criar nova compra"
- [ ] Resposta do usuário → re-execução do `apply_invoice_parse` com a decisão forçada (passa `forced_matches: dict[parsed_line_idx, purchase_id]`); para "Criar nova compra", força `create`

**Resolução de pending — statement matching**

- [ ] `kind="ambiguous_match"`: "A transação '{description}' R$ {value} casa com qual gasto fixo?" + `select_match_keyboard(entries)` + "Não casar (é gasto pontual)"
- [ ] Resposta → atualiza `bank_transaction.entry_id` ou deixa nulo + marca entry como pago; nova transação ou UPDATE

**Resolução de pending — delta sync (planilha)**

- [ ] `kind="ambiguous_match"`: "A linha '{description}' R$ {value} é o mesmo template que:" + `select_match_keyboard(candidates)` + "Criar template novo"
- [ ] Resposta → re-execução do delta sync forçando a decisão

**Resolução de pending — banco não identificado (extrato)**

- [ ] Caso o parser de extrato (feature 21) retorne `bank_name=None`: handler avalia se isso é bloqueante. **Decisão**: não é. Apenas loga `warning` e prossegue com a aplicação. Banco serve só de contexto; nada bloqueia. **Sem prompt no chat por enquanto** — esta UX fica para iteração futura quando relatos de match impreciso aparecerem

**`conversation_session` integration**

- [ ] Antes de qualquer pergunta inline: `set_state(session, telegram_user_id, state="awaiting_confirmation", payload={...}, updated_at=now)`
- [ ] Ao receber callback, lê `state_payload`. Se TTL expirou (`state_updated_at + 30min < now`): mensagem "Sessão expirou. Por favor reenvie o arquivo."; reset para `idle`; **não** persiste nada
- [ ] Ao confirmar/cancelar (sucesso ou erro): reset para `idle`; limpa `state_payload`
- [ ] **Helper `get_or_create_session`** mantém o invariante "1 linha por `telegram_user_id`" (PK em `conversation_session.telegram_user_id`)

**Idempotência**

- [ ] `idempotency_token` é UUID curto gerado no `file_handler` ao receber o documento; usado em:
  - `callback_data` dos botões
  - Caminho do arquivo persistido
  - Chave de cache no `state_payload`
- [ ] Botão clicado 2× rapidamente: 2ª chamada acha que `state` já não é mais `awaiting_*` → responde com "Essa ação já foi processada"; sem efeito colateral
- [ ] **Boa prática**: callback_handler chama `update.callback_query.answer()` imediatamente para marcar o botão como "respondido" no Telegram

**Logs**

- [ ] Em inglês (alinhado com convenção CLAUDE.md):
  - `info("file_handler: received document {} ({}) from {}", filename, mime, telegram_user_id)`
  - `info("file_handler: classified {} as {}", filename, category.value)`
  - `info("file_handler: applied {} ({} created, {} updated, {} pending) for {}", category, ...)`
  - `warning("file_handler: PDF image rejected for {}", filename)`
  - `warning("callback_handler: state expired for {}", telegram_user_id)`
- [ ] **Sem PII no log** — não logar conteúdo do arquivo, apenas filename + mime + telegram_user_id

**Tests (integration, com Bot mockado)**

- [ ] `test_handle_document_classifies_and_persists_spreadsheet_via_confirm` — fluxo feliz: upload → classifica como spreadsheet → confirma → service.apply → comita → mensagem-resumo enviada
- [ ] `test_handle_document_classifies_and_persists_invoice_via_confirm`
- [ ] `test_handle_document_classifies_and_persists_statement_via_confirm`
- [ ] `test_handle_document_pdf_image_replies_friendly_message_no_persistence`
- [ ] `test_handle_document_unknown_file_replies_friendly_no_persistence`
- [ ] `test_handle_document_budget_exceeded_replies_friendly`
- [ ] `test_handle_document_cancel_resets_to_idle`
- [ ] `test_callback_pending_invoice_card_not_found_lists_cards`
- [ ] `test_callback_pending_invoice_user_selects_card_persists`
- [ ] `test_callback_pending_invoice_user_clicks_register_new_responds_placeholder`
- [ ] `test_callback_pending_match_user_selects_existing_purchase_persists`
- [ ] `test_callback_pending_match_user_clicks_create_new_persists_new_purchase`
- [ ] `test_callback_pending_statement_user_selects_entry_marks_paid`
- [ ] `test_callback_pending_statement_user_clicks_no_match_persists_unattached`
- [ ] `test_callback_pending_delta_sync_user_selects_existing_template_updates`
- [ ] `test_callback_pending_delta_sync_user_clicks_create_new_template`
- [ ] `test_callback_state_expired_replies_session_expired_resets_idle`
- [ ] `test_callback_double_click_idempotent` — 2 clicks; 2º responde "ação já processada"; 0 efeitos colaterais
- [ ] `test_handle_document_uses_temp_file_and_cleans_up` — `tmp` deletado em sucesso, em erro, e em cancelamento
- [ ] `test_handle_document_does_not_persist_on_pending_only` — pending_question presente; rollback; query → 0 rows; após confirmar, persiste
- [ ] `pytest tests/integration/bot/test_file_handler.py tests/integration/bot/test_callback_handler.py` passa
- [ ] `ruff check polaris tests` passa

**Convenções**

- [ ] Async handler (PTB v20+); `async def`
- [ ] Mensagens UX em pt-BR (refatorar quando feature 42 chegar)
- [ ] Logs em inglês via `loguru`
- [ ] **Entrypoint comita** (CLAUDE.md UoW); service não comita
- [ ] Idempotência via UUID token

---

## Fora do Escopo

- **Orquestrador LLM com function calling** — bloco 1.4. Esta feature é máquina de estado determinística (escolha por botão), sem LLM no caminho da decisão
- **`conversation_session` completo (sliding window, TTL multi-tipo)** — feature [`40_conversation_session_state`](../../state.md). Aqui usamos placeholder mínimo
- **i18n pt-BR/en-US** — feature [`42_i18n_locale`](../../state.md). Mensagens hardcoded em pt-BR
- **Cadastrar cartão via chat** — feature [`35_tools_cards`](../../state.md). Aqui apenas mensagem placeholder
- **Resolução de banco via chat** (extrato) — fora; logamos warning e seguimos
- **Áudio** — feature [`44_telegram_voice_handler`](../../state.md). Não relevante para upload de arquivo
- **`ingestion_log`** — feature [`26_ingestion_log`](../26_ingestion_log/spec.md). Aqui apenas chamamos um helper placeholder
- **Cleanup de uploads abandonados** — feature [`51_session_cleanup_job`](../../state.md). Aqui só salvamos o arquivo
- **Suporte a multi-arquivo numa única mensagem** — fora; PRD assume 1 arquivo por mensagem
- **Auto-confirmação para arquivos pequenos** — fora; PRD §5.1.6 explicita "confirma para que eu processe?"
