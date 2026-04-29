# Tasks — Feature 26: ingestion_log

## Antes de Começar

Leia antes de escrever qualquer linha:

- `.specs/features/26_ingestion_log/spec.md`
- `CLAUDE.md`:
  - "DDD incremental — orchestration slice (`ingestion/audit/`) tem entidade mínima + mapper + repository + service"
  - "Convenções de nomenclatura"
- `.specs/schema.md` [`ingestion_log`](../../schema.md#ingestion_log)
- `polaris/db/models/ingestion_log.py` (feature 03)
- `polaris/db/mapper.py` — `Mapper` genérico
- `polaris/llm/...` — `LLMConfigService.load_or_default`
- `polaris/bot/handlers/file_handler.py` (feature 25) — refatoração mínima
- `polaris/bot/handlers/callback_handler.py` (feature 25) — onde apply_* é chamado

Não ler:

- Specs do bloco 1.4, 1.6 (consumidoras futuras)

---

## Plano de Execução

TDD aplica. CRUD trivial; nenhum domínio rico. Três grupos:

- **Grupo 1 — testes** (sequencial, **pausa para aprovação**): unit + integration tests + integração com file_handler.
- **Grupo 2 — slice `ingestion/audit/`** (paralelo com 3): domain + mapper + repository + service.
- **Grupo 3 — refactor de file_handler/callback_handler** (depende de 2): chamar `IngestionLogService.record(...)` antes de `apply_*` e propagar `ingestion_id`.

---

### Grupo 1 — Testes (um agente)

**Tarefa:** escrever testes — sem implementar.

1. Estrutura:
   - `tests/unit/ingestion/audit/__init__.py`
   - `tests/unit/ingestion/audit/test_ingestion_log_domain.py`
   - `tests/integration/ingestion/audit/__init__.py`
   - `tests/integration/ingestion/audit/test_ingestion_log_repository.py`
   - `tests/integration/ingestion/audit/test_ingestion_log_service.py`
   - Estender `tests/integration/bot/test_file_handler.py` com testes de integração que verificam `ingestion_log` populado

2. Cobertura conforme spec.

3. **Parar após criar testes.** Aguardar aprovação.

---

### Grupo 2 — Slice `ingestion/audit/` (um agente, paralelo com 3, após aprovação)

**Tarefa:** implementar a slice.

1. `polaris/db/enums.py` — adicionar (se não existe):
   ```python
   class IngestionStatus(str, Enum):
       ok = "ok"
       partial = "partial"
       failed = "failed"
   ```
   Verificar antes — feature 03 pode ter criado.

2. `polaris/ingestion/audit/__init__.py`:
   ```python
   from polaris.ingestion.audit.domain import IngestionLog
   from polaris.ingestion.audit.repository import IngestionLogRepository
   from polaris.ingestion.audit.service import IngestionLogService

   __all__ = ["IngestionLog", "IngestionLogRepository", "IngestionLogService"]
   ```

3. `polaris/ingestion/audit/domain.py`:
   ```python
   from dataclasses import dataclass
   from datetime import datetime
   from uuid import UUID

   from polaris.db.enums import IngestionStatus


   @dataclass
   class IngestionLog:
       id: UUID | None
       uploaded_file_ref: str
       uploaded_at: datetime
       llm_model: str
       raw_llm_response: str
       parsed_count: int
       flagged_count: int
       validation_status: IngestionStatus

       def __post_init__(self) -> None:
           if not self.uploaded_file_ref or not self.uploaded_file_ref.strip():
               raise ValueError("uploaded_file_ref is required")
           if self.parsed_count < 0:
               raise ValueError(f"parsed_count must be >= 0, got {self.parsed_count}")
           if self.flagged_count < 0:
               raise ValueError(f"flagged_count must be >= 0, got {self.flagged_count}")
   ```

4. `polaris/ingestion/audit/mapper.py`:
   ```python
   from polaris.db.mapper import Mapper
   from polaris.db.models.ingestion_log import IngestionLogModel
   from polaris.ingestion.audit.domain import IngestionLog


   class IngestionLogMapper(Mapper[IngestionLogModel, IngestionLog]):
       model_cls = IngestionLogModel
       entity_cls = IngestionLog
   ```

5. `polaris/ingestion/audit/repository.py`:
   ```python
   from uuid import UUID

   from sqlalchemy import select
   from sqlalchemy.orm import Session

   from polaris.db.models.ingestion_log import IngestionLogModel
   from polaris.ingestion.audit.domain import IngestionLog
   from polaris.ingestion.audit.mapper import IngestionLogMapper


   class IngestionLogRepository:
       def __init__(self, session: Session) -> None:
           self.session = session
           self.mapper = IngestionLogMapper()

       def insert(self, log: IngestionLog) -> IngestionLog:
           values = self.mapper.entity_to_columns(log)
           row = IngestionLogModel(**values)
           self.session.add(row)
           self.session.flush()
           return self.mapper.to_entity(row)

       def find_by_id(self, id_: UUID) -> IngestionLog | None:
           row = self.session.get(IngestionLogModel, id_)
           return self.mapper.to_entity(row) if row else None

       def list_recent(self, *, limit: int = 10) -> list[IngestionLog]:
           rows = self.session.execute(
               select(IngestionLogModel)
               .order_by(IngestionLogModel.uploaded_at.desc())
               .limit(limit)
           ).scalars().all()
           return [self.mapper.to_entity(r) for r in rows]
   ```

6. `polaris/ingestion/audit/service.py`:
   ```python
   from datetime import datetime, timezone

   from loguru import logger
   from sqlalchemy.orm import Session

   from polaris.db.enums import IngestionStatus
   from polaris.ingestion.audit.domain import IngestionLog
   from polaris.ingestion.audit.repository import IngestionLogRepository
   from polaris.llm.config_service import LLMConfigService  # adapt import path


   _MAX_RAW_RESPONSE = 8000


   def _truncate_raw(s: str | None) -> str | None:
       if s is None:
           return None
       if len(s) <= _MAX_RAW_RESPONSE:
           return s
       return s[:_MAX_RAW_RESPONSE] + "... [truncated]"


   class IngestionLogService:
       def __init__(self, session: Session) -> None:
           self.session = session
           self.repo = IngestionLogRepository(session)

       def record(
           self, *, uploaded_file_ref: str, parsed_count: int, flagged_count: int,
           llm_model: str | None = None, raw_llm_response: str | None = None,
           uploaded_at: datetime | None = None,
       ) -> IngestionLog:
           if parsed_count == 0:
               status = IngestionStatus.failed
           elif flagged_count == 0:
               status = IngestionStatus.ok
           else:
               status = IngestionStatus.partial

           if llm_model is None:
               cfg = LLMConfigService(self.session).load_or_default()
               llm_model = cfg.model

           log = IngestionLog(
               id=None,
               uploaded_file_ref=uploaded_file_ref,
               uploaded_at=uploaded_at or datetime.now(timezone.utc),
               llm_model=llm_model,
               raw_llm_response=_truncate_raw(raw_llm_response),
               parsed_count=parsed_count,
               flagged_count=flagged_count,
               validation_status=status,
           )
           saved = self.repo.insert(log)
           logger.info(
               "ingestion_log: recorded id={} status={} parsed={} flagged={}",
               saved.id, status.value, parsed_count, flagged_count,
           )
           return saved

       def record_failed(
           self, *, uploaded_file_ref: str, llm_model: str | None = None,
           raw_llm_response: str | None = None, error_message: str | None = None,
           uploaded_at: datetime | None = None,
       ) -> IngestionLog:
           if error_message:
               logger.error("ingestion_log: failed for {}: {}", uploaded_file_ref, error_message)
           return self.record(
               uploaded_file_ref=uploaded_file_ref, parsed_count=0, flagged_count=0,
               llm_model=llm_model, raw_llm_response=raw_llm_response,
               uploaded_at=uploaded_at,
           )
   ```

7. Re-exportar em `polaris/ingestion/__init__.py`:
   ```python
   from polaris.ingestion.audit import IngestionLogService

   __all__ = [
       # ... existentes
       "IngestionLogService",
   ]
   ```

8. Validar:
   - `pytest tests/unit/ingestion/audit tests/integration/ingestion/audit` passa

---

### Grupo 3 — Refactor de file_handler/callback_handler (um agente, depende de 2)

**Tarefa:** integrar `IngestionLogService` no fluxo de upload.

1. `polaris/bot/handlers/callback_handler.py` — em `_confirm_classification`:
   ```python
   from polaris.ingestion import IngestionLogService


   async def _confirm_classification(q, session, user_id, payload):
       category = payload["category"]
       file_path = Path(payload["file_path"])
       file_name = payload["file_name"]
       mime_type = payload.get("mime_type")

       audit = IngestionLogService(session)

       try:
           if category == "fixed_expenses_spreadsheet":
               from polaris.ingestion.parsers import parse_spreadsheet
               from polaris.expenses import ExpensesService

               parse_result = parse_spreadsheet(
                   path=file_path, original_name=file_name, session=session,
               )
               log = audit.record(
                   uploaded_file_ref=str(file_path),
                   parsed_count=len(parse_result.rows),
                   flagged_count=len(parse_result.flagged),
               )
               result = ExpensesService(session).apply_spreadsheet_delta(
                   parse_result, ingestion_id=log.id,
               )
               # ... pending_questions handling

           elif category == "credit_card_invoice":
               from polaris.ingestion.parsers import parse_invoice
               from polaris.cards import CardsService

               parse_result = parse_invoice(
                   path=file_path, original_name=file_name, session=session,
               )
               log = audit.record(
                   uploaded_file_ref=str(file_path),
                   parsed_count=len(parse_result.lines),
                   flagged_count=len(parse_result.flagged),
               )
               result = CardsService(session).apply_invoice_parse(
                   parse_result, ingestion_id=log.id,
               )
               # ... pending_questions handling

           elif category == "bank_statement":
               from polaris.ingestion.parsers import parse_statement
               from polaris.expenses import ExpensesService

               parse_result = parse_statement(
                   path=file_path, mime_type=mime_type, original_name=file_name, session=session,
               )
               log = audit.record(
                   uploaded_file_ref=str(file_path),
                   parsed_count=len(parse_result.transactions),
                   flagged_count=len(parse_result.flagged),
               )
               result = ExpensesService(session).apply_statement_parse(
                   parse_result, ingestion_id=log.id,
               )
               # ... pending_questions handling

           # commit on success path; rollback on pending
       except Exception as exc:
           session.rollback()
           audit_session = session  # reuse — mas precisamos novo session para record_failed
           # Decisão: log structured (loguru) já cobre; record_failed seria ideal mas
           # o session pode estar em estado ruim após rollback. Adiar para escopo robusto.
           raise
   ```

2. `polaris/bot/handlers/file_handler.py` — adicionar `record_failed` para PdfImageError/UnknownFileError:
   ```python
   except PdfImageError as exc:
       with get_session() as audit_session:
           IngestionLogService(audit_session).record_failed(
               uploaded_file_ref=str(persisted),
               error_message=f"PDF image rejected: {exc.chars_per_page:.1f} chars/page",
           )
           audit_session.commit()
       await update.message.reply_text(M.PDF_IMAGE_REJECTED)
       _safe_unlink(persisted)
       return

   except UnknownFileError:
       with get_session() as audit_session:
           IngestionLogService(audit_session).record_failed(
               uploaded_file_ref=str(persisted),
               error_message="LLM categorized as unknown",
           )
           audit_session.commit()
       await update.message.reply_text(M.UNKNOWN_FILE)
       _safe_unlink(persisted)
       return
   ```

3. Validar:
   - `pytest tests/integration/bot/test_file_handler.py` continua passando + novos testes de feature 26 passam
   - `pytest` (suíte completa) passa
   - `ruff check polaris tests` passa

---

## Condição de Conclusão

- Todos os critérios de aceitação do `spec.md` satisfeitos.
- `pytest tests/unit/ingestion/audit tests/integration/ingestion/audit tests/integration/bot` passa.
- `pytest` (suíte completa) passa.
- `ruff check polaris tests` passa.
- Atualizar `.specs/state.md`: `26_ingestion_log` → `concluida`.
- Registrar em `.specs/notes.md`:
  - **`validation_status`** calculado pelo service (não pelo `__post_init__`) — domain trivial preserva flexibilidade
  - **`raw_llm_response` truncado a 8000 chars** — chute baseado em payloads típicos; ajustar se necessário
  - **`record_failed` em path de erro abre nova session** — porque a session do contexto pode estar em estado ruim após rollback. Trade-off: 1 conexão extra; auditoria garantida mesmo em falha
  - **`pending_questions` não contam como `flagged`** — flagged é "linha inválida"; pending é "decisão de usuário". Documentar para futuras specs e relatórios
  - **`ingestion_log` é append-only** (sem upsert) — auditoria pura
