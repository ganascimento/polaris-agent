# Tasks — Feature 25: ingestion_inline_confirmation

## Antes de Começar

Leia antes de escrever qualquer linha:

- `.specs/features/25_ingestion_inline_confirmation/spec.md`
- `CLAUDE.md`:
  - "Camadas — controller (`bot/`)", "Transação / Unit of Work" (entrypoint comita)
  - "Anti-padrões"
- `.specs/prd.md` [§5.1.6 Classificação e roteamento](../../prd.md#516-classificação-e-roteamento-do-arquivo-recebido) — texto exato da rejeição de PDF imagem; confirmação ao usuário antes de persistir
- `.specs/prd.md` [§5.6.5 Estado da conversa](../../prd.md#565-estado-da-conversa-e-continuidade)
- `.specs/prd.md` [§9.1](../../prd.md#91-onboarding-inicial--primeiro-upload-da-planilha) e [§9.2](../../prd.md#92-ingestão-recorrente--fatura-ou-extrato-mensal)
- `.specs/schema.md` [`conversation_session`](../../schema.md#conversation_session)
- `polaris/bot/main.py` (feature 07) — onde está cabeada a `Application`; **não** modificar `run_polling()`
- `polaris/bot/gateway.py` (feature 08) — gateway de autorização que precede todo handler
- `polaris/ingestion/__init__.py` (feature 18) — `classify_file`, `FileCategory`, `PdfImageError`, `UnknownFileError`
- `polaris/ingestion/parsers/__init__.py` (features 19/20/21) — `parse_spreadsheet`, `parse_invoice`, `parse_statement`
- `polaris/expenses/__init__.py` (features 22/24) — `ExpensesService`, `DeltaSyncResult`, `StatementApplyResult`, `PendingQuestion`s
- `polaris/cards/__init__.py` (feature 23) — `CardsService`, `InvoiceApplyResult`, `InvoicePendingQuestion`
- `polaris/llm` (feature 13) — `BudgetExceededError`
- `polaris/db/engine.py` — `get_session` (entrypoint abre)
- `.specs/notes.md`: feature 07 sobre PTB blocking, feature 08 sobre mensagem bootstrap; padrão `owns_session` (features 10, 18)

Não ler:

- Specs do bloco 1.3, 1.4 (ainda não relevantes)

---

## Plano de Execução

TDD aplica. Handlers async com PTB v20+; tests usam `update`/`context` mocks. Quatro grupos:

- **Grupo 1 — testes** (sequencial, **pausa para aprovação**): integration tests cobrindo fluxos felizes e error paths.
- **Grupo 2 — helpers (state, payload, keyboard, messages)** (paralelo com 3): `_payload.py`, `inline_keyboard.py`, `_messages.py`, placeholder `polaris/conversation/__init__.py`.
- **Grupo 3 — `file_handler.py`** (paralelo com 2): handler de upload com classify + parse + apply.
- **Grupo 4 — `callback_handler.py` + integração**: dispatcher de callbacks; depende de 2 e 3.

---

### Grupo 1 — Testes (um agente)

**Tarefa:** escrever os testes — sem implementar.

1. Estrutura:
   - `tests/integration/bot/__init__.py` (criar se não existe)
   - `tests/integration/bot/test_file_handler.py`
   - `tests/integration/bot/test_callback_handler.py`
   - `tests/integration/bot/conftest.py` com fixtures de Update/Context mockados

2. Helpers em conftest:
   ```python
   from unittest.mock import AsyncMock, MagicMock
   from telegram import Update, Document, Message, User, Chat, CallbackQuery
   from telegram.ext import ContextTypes


   @pytest.fixture
   def mock_update_with_document(tmp_path):
       def _factory(*, file_name: str = "test.csv", mime_type: str = "text/csv", content: bytes = b"a;b;c\n1;2;3"):
           p = tmp_path / file_name
           p.write_bytes(content)

           file_obj = AsyncMock()
           file_obj.download_to_drive = AsyncMock(side_effect=lambda dst: p.rename(dst))

           document = MagicMock(spec=Document)
           document.file_name = file_name
           document.mime_type = mime_type
           document.get_file = AsyncMock(return_value=file_obj)

           message = MagicMock(spec=Message)
           message.document = document
           message.reply_text = AsyncMock()
           message.reply_html = AsyncMock()

           user = MagicMock(spec=User)
           user.id = 12345

           update = MagicMock(spec=Update)
           update.effective_user = user
           update.effective_message = message
           update.message = message
           update.callback_query = None
           return update
       return _factory


   @pytest.fixture
   def mock_callback_update():
       def _factory(*, callback_data: str, telegram_user_id: int = 12345):
           q = MagicMock(spec=CallbackQuery)
           q.data = callback_data
           q.answer = AsyncMock()
           q.edit_message_text = AsyncMock()

           user = MagicMock(spec=User)
           user.id = telegram_user_id

           update = MagicMock(spec=Update)
           update.callback_query = q
           update.effective_user = user
           update.message = None
           return update
       return _factory


   @pytest.fixture
   def mock_context():
       ctx = MagicMock(spec=ContextTypes.DEFAULT_TYPE)
       ctx.bot = AsyncMock()
       ctx.bot.send_message = AsyncMock()
       return ctx
   ```

3. Casos a cobrir conforme spec; cada um com `@pytest.mark.asyncio`. Usar `integration_db_session` para verificar persistência.

4. **Parar após criar testes.** Aguardar aprovação.

---

### Grupo 2 — Helpers (um agente, paralelo com 3, após aprovação)

**Tarefa:** implementar `_payload.py`, `inline_keyboard.py`, `_messages.py`, e placeholder de `polaris/conversation/__init__.py`.

1. `polaris/bot/handlers/__init__.py` (vazio).

2. `polaris/bot/handlers/_payload.py`:
   ```python
   from typing import Any
   from uuid import UUID, uuid4


   def new_idempotency_token() -> str:
       return uuid4().hex[:16]


   def encode_pending_state(
       *, kind: str, step: str, idempotency_token: str, **extra
   ) -> dict[str, Any]:
       """Return dict suitable for conversation_session.state_payload."""
       return {
           "kind": kind, "step": step, "token": idempotency_token, **extra,
       }


   def decode_callback_data(data: str) -> tuple[str, str, int | None]:
       """callback_data format: '<kind>:<token>:<choice_index>?'"""
       parts = data.split(":")
       kind = parts[0]
       token = parts[1] if len(parts) > 1 else ""
       choice = int(parts[2]) if len(parts) > 2 else None
       return kind, token, choice
   ```

3. `polaris/bot/handlers/inline_keyboard.py`:
   ```python
   from telegram import InlineKeyboardButton, InlineKeyboardMarkup


   def confirm_classification_keyboard(token: str) -> InlineKeyboardMarkup:
       return InlineKeyboardMarkup([[
           InlineKeyboardButton("✅ Confirmar", callback_data=f"confirm_classify:{token}:1"),
           InlineKeyboardButton("❌ Cancelar", callback_data=f"cancel:{token}:0"),
       ]])


   def select_card_keyboard(*, token: str, cards: list, with_register_new: bool = True) -> InlineKeyboardMarkup:
       buttons = [
           [InlineKeyboardButton(f"💳 {c.nickname} (final {c.last_four_digits or '?'})",
                                  callback_data=f"select_card:{token}:{i}")]
           for i, c in enumerate(cards)
       ]
       if with_register_new:
           buttons.append([InlineKeyboardButton("➕ Cadastrar novo cartão",
                                                  callback_data=f"register_card:{token}:0")])
       buttons.append([InlineKeyboardButton("❌ Cancelar", callback_data=f"cancel:{token}:0")])
       return InlineKeyboardMarkup(buttons)


   def select_match_keyboard(*, token: str, candidates: list, label_fn, with_create_new: bool = True) -> InlineKeyboardMarkup:
       buttons = [
           [InlineKeyboardButton(label_fn(c, i), callback_data=f"select_match:{token}:{i}")]
           for i, c in enumerate(candidates)
       ]
       if with_create_new:
           buttons.append([InlineKeyboardButton("➕ Criar novo",
                                                  callback_data=f"create_new:{token}:0")])
       buttons.append([InlineKeyboardButton("❌ Cancelar", callback_data=f"cancel:{token}:0")])
       return InlineKeyboardMarkup(buttons)
   ```

4. `polaris/bot/handlers/_messages.py` — strings em pt-BR:
   ```python
   PDF_IMAGE_REJECTED = (
       "Recebi um PDF em formato de imagem. Por favor, envie a versão em texto — "
       "geralmente exportada direto do site do banco. Não faço OCR."
   )
   UNKNOWN_FILE = (
       "Não consegui identificar esse arquivo. Esperava planilha de gastos, "
       "fatura de cartão ou extrato bancário."
   )

   def budget_exceeded(reset_date: str) -> str:
       return f"Limite mensal de uso da IA atingido. Reset em {reset_date}."

   def confirm_classification(category_label: str, summary: str) -> str:
       return f"Identifiquei isso como **{category_label}**.\n\n{summary}\n\nConfirma para que eu processe?"

   def operation_canceled() -> str:
       return "Operação cancelada. Você pode reenviar quando quiser."

   def state_expired() -> str:
       return "Sessão expirou (TTL 30min). Por favor reenvie o arquivo."

   def already_processed() -> str:
       return "Essa ação já foi processada."

   def card_not_found(last4: str | None) -> str:
       suf = f" (final {last4})" if last4 else ""
       return f"Identifiquei uma fatura mas não reconheci o cartão{suf}. Qual desses é o seu cartão?"

   def card_register_via_cli_placeholder() -> str:
       return (
           "Cadastro de cartão via chat ainda não está disponível. "
           "Por enquanto, cadastre via CLI: `polaris cards add ...` (em breve via chat)."
       )

   def ambiguous_invoice_match(parsed_line) -> str:
       return f"A linha '{parsed_line.description}' R$ {parsed_line.value} pode ser parcela de:"

   def ambiguous_statement_match(tx) -> str:
       return f"A transação '{tx.description}' R$ {tx.value} casa com qual gasto fixo?"

   def ambiguous_template_match(parsed_row) -> str:
       return f"A linha '{parsed_row.description}' R$ {parsed_row.value} é o mesmo template que:"

   def summary_spreadsheet(result) -> str:
       return (
           f"Sincronizado: {len(result.created)} criados, {len(result.updated)} atualizados, "
           f"{len(result.disabled)} desativados, {len(result.unchanged)} sem mudança."
       )

   def summary_invoice(result) -> str:
       return (
           f"Fatura processada: {len(result.created_purchases)} novas compras, "
           f"{len(result.matched_purchases)} parcelas casadas, {len(result.created_lines)} linhas."
       )

   def summary_statement(result) -> str:
       return (
           f"Importei {len(result.created_transactions)} transações, "
           f"{len(result.updated_transactions)} atualizadas, "
           f"{result.duplicates} duplicatas ignoradas, "
           f"{len(result.entries_marked_paid)} contas marcadas como pagas."
       )
   ```

5. `polaris/conversation/__init__.py` (placeholder mínimo — feature 40 expande):
   ```python
   from datetime import datetime, timedelta, timezone

   from sqlalchemy.orm import Session

   from polaris.db.models.conversation_session import ConversationSessionModel


   _STATE_TTL = timedelta(minutes=30)


   def get_state_payload(session: Session, telegram_user_id: int) -> tuple[str | None, dict | None, bool]:
       """Return (state, payload, expired). If row missing → (None, None, False)."""
       row = session.get(ConversationSessionModel, telegram_user_id)
       if row is None:
           return None, None, False
       expired = row.state_updated_at + _STATE_TTL < datetime.now(timezone.utc)
       return row.state, row.state_payload, expired


   def set_state(session: Session, telegram_user_id: int, *, state: str, payload: dict) -> None:
       row = session.get(ConversationSessionModel, telegram_user_id)
       now = datetime.now(timezone.utc)
       if row is None:
           row = ConversationSessionModel(
               telegram_user_id=telegram_user_id,
               state=state, state_payload=payload,
               recent_exchanges=[], state_updated_at=now, last_message_at=now,
           )
           session.add(row)
       else:
           row.state = state
           row.state_payload = payload
           row.state_updated_at = now
           row.last_message_at = now
       session.flush()


   def reset_to_idle(session: Session, telegram_user_id: int) -> None:
       set_state(session, telegram_user_id, state="idle", payload={})
   ```

---

### Grupo 3 — `file_handler.py` (um agente, paralelo com 2, após aprovação)

**Tarefa:** implementar o handler de documento.

1. `polaris/bot/handlers/file_handler.py`:
   ```python
   import shutil
   from datetime import datetime, timezone
   from pathlib import Path

   from loguru import logger
   from telegram import Update
   from telegram.ext import ContextTypes

   from polaris.bot.gateway import authorize_or_log  # feature 08
   from polaris.bot.handlers import _messages as M
   from polaris.bot.handlers._payload import encode_pending_state, new_idempotency_token
   from polaris.bot.handlers.inline_keyboard import confirm_classification_keyboard
   from polaris.config import get_settings
   from polaris.conversation import set_state
   from polaris.db.engine import get_session
   from polaris.ingestion import (
       FileCategory,
       PdfImageError,
       UnknownFileError,
       classify_file,
   )
   from polaris.llm import BudgetExceededError


   async def handle_document(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
       user_id = update.effective_user.id
       if not authorize_or_log(user_id):
           return

       doc = update.message.document
       file_name = doc.file_name or "upload.bin"
       mime = doc.mime_type
       logger.info("file_handler: received document {} ({}) from {}", file_name, mime, user_id)

       token = new_idempotency_token()
       settings = get_settings()
       upload_dir = Path(settings.data_dir) / "uploads" / str(user_id)
       upload_dir.mkdir(parents=True, exist_ok=True)
       suffix = Path(file_name).suffix
       persisted = upload_dir / f"{token}{suffix}"

       try:
           tg_file = await doc.get_file()
           await tg_file.download_to_drive(custom_path=str(persisted))
       except Exception as exc:
           logger.error("file_handler: download failed for {}: {}", file_name, exc)
           await update.message.reply_text("Erro ao baixar o arquivo. Tente novamente.")
           return

       try:
           with get_session() as session:
               try:
                   result = classify_file(
                       path=persisted, mime_type=mime,
                       original_name=file_name, session=session,
                   )
                   session.commit()
               except PdfImageError as exc:
                   logger.warning("file_handler: PDF image rejected for {}", file_name)
                   await update.message.reply_text(M.PDF_IMAGE_REJECTED)
                   _safe_unlink(persisted)
                   return
               except UnknownFileError:
                   logger.info("file_handler: unknown file {}", file_name)
                   await update.message.reply_text(M.UNKNOWN_FILE)
                   _safe_unlink(persisted)
                   return
               except BudgetExceededError as exc:
                   await update.message.reply_text(
                       M.budget_exceeded(exc.reset_date.strftime("%d/%m/%Y"))
                   )
                   _safe_unlink(persisted)
                   return

               logger.info("file_handler: classified {} as {}", file_name, result.category.value)

               with get_session() as session2:
                   set_state(
                       session2, user_id,
                       state="awaiting_file_classification",
                       payload=encode_pending_state(
                           kind="classification", step="confirm",
                           idempotency_token=token,
                           category=result.category.value,
                           file_path=str(persisted),
                           file_name=file_name,
                           mime_type=mime,
                       ),
                   )
                   session2.commit()

               summary = _classification_summary(result.category, file_name)
               await update.message.reply_text(
                   M.confirm_classification(_label(result.category), summary),
                   reply_markup=confirm_classification_keyboard(token),
                   parse_mode="Markdown",
               )
       except Exception as exc:
           logger.exception("file_handler: unexpected error processing {}: {}", file_name, exc)
           await update.message.reply_text("Erro ao processar o arquivo.")
           _safe_unlink(persisted)


   def _safe_unlink(path: Path) -> None:
       try:
           path.unlink(missing_ok=True)
       except OSError as exc:
           logger.warning("file_handler: failed to unlink {}: {}", path, exc)


   def _label(c: FileCategory) -> str:
       return {
           FileCategory.fixed_expenses_spreadsheet: "planilha de gastos fixos",
           FileCategory.bank_statement: "extrato bancário",
           FileCategory.credit_card_invoice: "fatura do cartão",
           FileCategory.unknown: "arquivo desconhecido",
       }[c]


   def _classification_summary(c: FileCategory, file_name: str) -> str:
       return f"Arquivo: {file_name}"
   ```

---

### Grupo 4 — `callback_handler.py` + integração (um agente, depende de 2 e 3)

**Tarefa:** implementar o callback handler com despacho por kind.

1. `polaris/bot/handlers/callback_handler.py`:
   ```python
   from datetime import datetime, timezone
   from pathlib import Path
   from uuid import UUID

   from loguru import logger
   from telegram import Update
   from telegram.ext import ContextTypes

   from polaris.bot.handlers import _messages as M
   from polaris.bot.handlers._payload import decode_callback_data
   from polaris.bot.handlers.inline_keyboard import (
       select_card_keyboard,
       select_match_keyboard,
   )
   from polaris.cards import CardsService
   from polaris.conversation import get_state_payload, reset_to_idle, set_state
   from polaris.db.engine import get_session
   from polaris.expenses import ExpensesService
   from polaris.ingestion import FileCategory
   from polaris.ingestion.parsers import (
       parse_invoice,
       parse_spreadsheet,
       parse_statement,
   )


   async def handle_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
       q = update.callback_query
       await q.answer()  # mark as responded
       user_id = update.effective_user.id
       kind, token, choice = decode_callback_data(q.data)
       logger.info("callback_handler: received kind={} token={} choice={} from {}", kind, token, choice, user_id)

       with get_session() as session:
           state, payload, expired = get_state_payload(session, user_id)
           if state is None or payload is None or payload.get("token") != token:
               await q.edit_message_text(M.already_processed())
               return
           if expired:
               reset_to_idle(session, user_id)
               session.commit()
               await q.edit_message_text(M.state_expired())
               return

           try:
               if kind == "cancel":
                   reset_to_idle(session, user_id)
                   session.commit()
                   await q.edit_message_text(M.operation_canceled())
                   return
               if kind == "confirm_classify":
                   await _confirm_classification(q, session, user_id, payload)
                   return
               if kind == "select_card":
                   await _resolve_card(q, session, user_id, payload, choice)
                   return
               if kind == "register_card":
                   await q.edit_message_text(M.card_register_via_cli_placeholder())
                   reset_to_idle(session, user_id)
                   session.commit()
                   return
               if kind == "select_match":
                   await _resolve_match(q, session, user_id, payload, choice)
                   return
               if kind == "create_new":
                   await _resolve_create_new(q, session, user_id, payload)
                   return
               logger.warning("callback_handler: unknown kind {}", kind)
           except Exception as exc:
               logger.exception("callback_handler: error processing kind={}: {}", kind, exc)
               session.rollback()
               await q.edit_message_text("Erro ao processar resposta. Tente reenviar o arquivo.")
               reset_to_idle(session, user_id)
               session.commit()
   ```

2. Funções `_confirm_classification`, `_resolve_card`, `_resolve_match`, `_resolve_create_new`:
   - `_confirm_classification`: lê `category` do payload, executa parser correspondente, chama `apply_*` no service. Se `pending_questions`, **rollback** + `set_state(awaiting_confirmation)` + envia teclado adequado. Se sem pending, `commit` + envia summary
   - `_resolve_card`: assume payload `kind="invoice_card_pending"`; carrega `parse_result` do disk (re-parse) ou re-call `parse_invoice` (a primeira execução já dropou o objeto; precisamos re-parsear OU serializar `parse_result` no payload; **decisão simples**: re-parsear). Aplica `apply_invoice_parse` forçando `card_id`. Comita ou pendência adicional
   - `_resolve_match`: aplica decisão forçada (`forced_matches: dict[idx, purchase_id]`). Service precisa aceitar esse argumento — extender `apply_invoice_parse(*, forced_matches=None)` e `apply_statement_parse(*, forced_entry_match=None)` etc.
   - `_resolve_create_new`: análogo, força criação

3. **Decisão arquitetural**: re-parsear o arquivo em cada callback é mais simples que serializar `ParseResult` no payload. Custo: re-extrai PDF + 1 chamada LLM extra (caro). **Alternativa**: serializar `parse_result` (Pydantic JSON) no `state_payload`. Recomendar **serializar** para evitar custo LLM duplicado:
   ```python
   payload = encode_pending_state(
       ..., parse_result_json=parse_result.model_dump_json(),
   )
   ```
   No callback: `parse_result = ParseResultModel.model_validate_json(payload["parse_result_json"])`.

4. Estender services para aceitar `forced_matches`:
   - `CardsService.apply_invoice_parse(parse, *, ingestion_id=None, now=None, forced_card_id: UUID | None = None, forced_matches: dict[int, UUID] | None = None) -> InvoiceApplyResult` — `forced_card_id` substitui resolução por `last_four_digits`; `forced_matches[parsed_line_idx] = purchase_id` substitui matcher para essa linha
   - `ExpensesService.apply_statement_parse(... forced_entry_matches: dict[int, UUID | None] | None = None)` — `None` significa "não casar com entry" (pontual)
   - `ExpensesService.apply_spreadsheet_delta(... forced_template_matches: dict[parsed_row_idx, UUID | None] | None = None)` — `None` significa criar template novo

   **Implementação**: opcional mas necessária para resolução. Se ficar grande, adicionar em features 22/23/24 retroativamente. Para o MVP desta feature, **emitir mensagens placeholder** `"Esta resolução será habilitada em iteração futura"` para os 3 casos `select_match` e seguir o caminho cancelar — **simplifica** a entrega da feature 25 ao custo de não fechar 100% dos pending paths. Documentar em notes.

5. Integrar no `polaris/bot/main.py`:
   ```python
   from telegram.ext import CallbackQueryHandler, MessageHandler, filters

   from polaris.bot.handlers.callback_handler import handle_callback
   from polaris.bot.handlers.file_handler import handle_document


   def register_handlers(application) -> None:
       application.add_handler(MessageHandler(filters.Document.ALL, handle_document))
       application.add_handler(CallbackQueryHandler(handle_callback))
   ```

6. Validar:
   - `pytest tests/integration/bot/test_file_handler.py tests/integration/bot/test_callback_handler.py -v` passa
   - `pytest` (suíte completa) passa
   - `ruff check polaris tests` passa

**Convenções obrigatórias:**

- `await update.callback_query.answer()` **imediatamente** no handler
- Entrypoint comita ou rollback; service não comita
- Logs em inglês; mensagens UX em pt-BR
- Idempotência via `idempotency_token`

---

## Condição de Conclusão

- Todos os critérios de aceitação do `spec.md` satisfeitos.
- `pytest tests/integration/bot/test_file_handler.py tests/integration/bot/test_callback_handler.py` passa.
- `pytest` (suíte completa) passa.
- `ruff check polaris tests` passa.
- Atualizar `.specs/state.md`: `25_ingestion_inline_confirmation` → `concluida`.
- Registrar em `.specs/notes.md`:
  - **`parse_result` serializado em `state_payload`** (Pydantic `model_dump_json`) para evitar re-parsing (e custo LLM duplicado) ao processar callback. Funciona porque o tamanho cabe em `state_payload` (JSON column); cuidado se um extrato gigantesco estourar o limite — fallback re-parse pode ser implementado depois
  - **`forced_*` matches em services** — features 22, 23, 24 podem ter sido entregues sem esse parâmetro; adicionar retroativamente OU adiar essa UX para feature posterior. Decisão MVP: adicionar `forced_matches` para invoice (feature 23) e `forced_entry_matches` para statement (feature 24); deltas de planilha (feature 22) ficam com cancelar como única opção em ambíguos no MVP
  - **Mensagens UX em pt-BR hardcoded** — `polaris/bot/handlers/_messages.py` é o ponto de refatoração quando feature 42 (`i18n`) chegar
  - **Cadastrar cartão via chat** — placeholder; remoção do placeholder fica para feature 35 (`tools_cards`)
  - **TTL de 30min** no `state_payload` é o default da `conversation_session` (PRD §5.6.5); cleanup completo é feature 51
