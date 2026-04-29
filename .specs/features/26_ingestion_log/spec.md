# Feature 26 — ingestion_log

## Objetivo

Entregar a **escrita auditável** em `ingestion_log` ([schema.md](../../schema.md#ingestion_log)) para cada execução de parser. Tabela já existe (criada pela feature 03); esta feature entrega **o helper de escrita** que classifiers/parsers/services chamam para registrar:

- `id` — UUID gerado
- `uploaded_file_ref` — caminho do arquivo persistido (ver feature 25)
- `uploaded_at` — timestamp da chegada
- `llm_model` — modelo ativo no momento (lido de `llm_config`)
- `raw_llm_response` — resposta bruta do LLM (truncada a um limite); string vazia quando o caminho da execução não chamou LLM (heurística pura), alinhado ao modelo atual `NOT NULL`
- `parsed_count` — contagem de linhas válidas (`SpreadsheetParseResult.rows`, `InvoiceParseResult.lines`, `StatementParseResult.transactions`)
- `flagged_count` — contagem de linhas em `flagged`
- `validation_status` — enum `ok | partial | failed`:
  - `ok` se `flagged_count == 0` e `parsed_count > 0`
  - `partial` se `flagged_count > 0` e `parsed_count > 0`
  - `failed` se `parsed_count == 0` (LLM falhou completamente, ou planilha vazia, ou rejeição estrutural)

A feature provê:

1. **Repository + Mapper** dentro de uma slice `polaris/ingestion/audit/` (orchestration; sem domain rico — segue padrão CLAUDE.md "DDD incremental"; entidade mínima + mapper + repo).
2. **Service `IngestionLogService.record(...)` que devolve `ingestion_id: UUID`** — chamado **antes** dos services de matching (`ExpensesService.apply_*`, `CardsService.apply_invoice_parse`) para que o `ingestion_id` seja referenciado nas linhas criadas.
3. **Captura de `raw_llm_response`** via callback handler já existente (feature 12) ou via parâmetro explícito passado pelos parsers — **decisão**: parâmetro explícito (callback handler de `llm_usage` é por chamada; aqui queremos a resposta da chamada que produziu o output mais relevante — a do parser. Parsers passam `raw_llm_response` opcional; default `None`).

A feature **não** modifica os parsers de features 19-21 (eles já existem); modifica os **callers** (file_handler de feature 25, futuros workflows da CLI) para chamar `record(...)` antes de aplicar e referenciar o `ingestion_id` ao chamar services. Como feature 25 já é entregue, esta feature inclui a refatoração mínima de `file_handler.py` para usar o helper.

Destrava: completa o ciclo da ingestão. Permite consulta histórica via futuras CLI/tools.

---

## Referência nos Specs

- CLAUDE.md: "Estrutura de pastas / `ingestion/`"; "DDD incremental — orchestration slice tem só `service.py` (+ entidade mínima + repository.py + mapper.py)"
- prd.md: [§5.1.1, §5.1.4, §5.1.5](../../prd.md#51-ingestão-de-dados) — referências a "registro em `ingestion_log`" no fluxo
- schema.md: [`ingestion_log`](../../schema.md#ingestion_log) — tabela
- tools.md: — (uso interno; sem tool exposta no MVP)
- use_cases.md: §3 ("Registro em ingestion_log com status e métricas")

---

## Arquivos Envolvidos

**Criar:**

- `polaris/ingestion/audit/__init__.py` — re-exporta `IngestionLog`, `IngestionLogService`, `IngestionLogRepository`, `IngestionStatus`
- `polaris/ingestion/audit/domain.py`:
  - `@dataclass class IngestionLog`: `id: UUID | None`, `uploaded_file_ref: str`, `uploaded_at: datetime`, `llm_model: str`, `raw_llm_response: str`, `parsed_count: int`, `flagged_count: int`, `validation_status: IngestionStatus`
  - **Sem métodos de regra** (CRUD trivial; não há invariante além do `validation_status` derivado dos counts — calculado fora da entidade no service)
  - Usa `IngestionStatus` já existente em `polaris/db/enums.py` (`ok | partial | failed`), que é o enum usado por `IngestionLogModel`
- `polaris/ingestion/audit/mapper.py`:
  - `class IngestionLogMapper(Mapper[IngestionLogModel, IngestionLog])`
- `polaris/ingestion/audit/repository.py`:
  - `class IngestionLogRepository`:
    - `def insert(self, log: IngestionLog) -> IngestionLog` — INSERT direto (não há UNIQUE; cada execução é distinta)
    - `def find_by_id(self, id_: UUID) -> IngestionLog | None`
    - `def list_recent(self, *, limit: int = 10) -> list[IngestionLog]` — para futuras queries de auditoria
- `polaris/ingestion/audit/service.py`:
  - `class IngestionLogService`:
    - `def __init__(self, session: Session) -> None`
    - `def record(self, *, uploaded_file_ref: str, parsed_count: int, flagged_count: int, llm_model: str | None = None, raw_llm_response: str | None = None, uploaded_at: datetime | None = None) -> IngestionLog` — calcula `validation_status` automaticamente; retorna entidade com `id` populado
    - `def record_failed(self, *, uploaded_file_ref: str, llm_model: str | None = None, raw_llm_response: str | None = None, error_message: str | None = None, uploaded_at: datetime | None = None) -> IngestionLog` — atalho para o caso de exceção (`parsed_count=0`, `flagged_count=0`, `validation_status=failed`); o `error_message` vai pro log estruturado loguru, **não** pra coluna (schema não tem coluna pra isso; se precisar adicionar, vai numa migration nova)
- `tests/unit/ingestion/audit/test_ingestion_log_domain.py` — só validação do dataclass + cálculo de `validation_status`
- `tests/integration/ingestion/audit/test_ingestion_log_repository.py`
- `tests/integration/ingestion/audit/test_ingestion_log_service.py`

**Modificar:**

- `polaris/db/enums.py` — confirmar `class IngestionStatus(str, Enum)` com `ok | partial | failed` (criado pela feature 03; não duplicar)
- `polaris/db/models/ingestion_log.py` — confirmar que existe e o shape bate; possíveis ajustes em `Mapped[]` se feature 03 deixou diferente (não esperado; alinha-se à `schema.md`)
- `polaris/bot/handlers/file_handler.py` (feature 25) — chamar `IngestionLogService.record(...)` **após** parser e **antes** de `apply_*`, passando o `ingestion_id` ao service. Refactor pequeno
- `polaris/ingestion/__init__.py` — re-exportar `IngestionLogService`

---

## Critérios de Aceitação

**Domínio**

- [ ] `IngestionLog` é dataclass simples; `__post_init__` valida: `uploaded_file_ref` não-vazio, `parsed_count >= 0`, `flagged_count >= 0`
- [ ] `validation_status` **não é calculado** no `__post_init__` (vem do service). Se passado inconsistente (ex.: `validation_status=ok` mas `flagged_count > 0`), o domain **não corrige** — apenas armazena. Service é responsável pelo cálculo correto

**IngestionStatus**

- [ ] Enum em `polaris/db/enums.py`: `IngestionStatus.ok = "ok"`, `partial = "partial"`, `failed = "failed"`
- [ ] Mapper sabe converter de string DB → enum e vice-versa

**Mapper**

- [ ] Roundtrip `to_model` / `to_entity` preserva todos os campos
- [ ] `raw_llm_response` truncado para os primeiros **8000 chars** + marcador `... [truncated]` antes de persistir (proteção contra response gigante; documenta-se que é estimativa)
- [ ] `uploaded_at` UTC

**Repository**

- [ ] `insert(log)`: `session.add(model)` + `session.flush()`; retorna entidade reidratada
- [ ] `find_by_id`: query por PK
- [ ] `list_recent(limit=10)`: ordem `uploaded_at DESC`
- [ ] **Sem upsert** — `ingestion_log` é append-only (auditoria); cada execução é distinta

**Service**

- [ ] `record(...)`:
  - Calcula `validation_status`:
    - `parsed_count == 0` → `failed`
    - `flagged_count == 0` → `ok`
    - else → `partial`
  - `uploaded_at` default `datetime.now(timezone.utc)`
  - `llm_model` quando não informado: lê de `llm_config` via `LLMConfigService.load_or_default(session)` (feature 09)
  - Trunca `raw_llm_response` para os primeiros 8000 chars + marcador `... [truncated]` (no service; mapper recebe já-truncado). Se `None`, normaliza para `""`
  - `repo.insert(...)`; retorna entidade com `id`
- [ ] `record_failed(...)`:
  - `parsed_count=0`, `flagged_count=0`, `validation_status=failed`
  - Log error via `loguru` com `error_message` em inglês
- [ ] **Service não comita** (entrypoint)

**Integração com `file_handler` (feature 25)**

- [ ] Em `_confirm_classification` (do callback_handler) ou `handle_document` (file_handler), **após** parser executar e **antes** de `service.apply_*`, chamar:
  ```python
  ingestion_service = IngestionLogService(session)
  log = ingestion_service.record(
      uploaded_file_ref=str(persisted_path),
      parsed_count=len(parse_result.rows or parse_result.lines or parse_result.transactions),
      flagged_count=len(parse_result.flagged),
      raw_llm_response="",  # parsers não expõem raw response no MVP
  )
  result = service.apply_*(parse_result, ingestion_id=log.id)
  ```
- [ ] Em PdfImageError / UnknownFileError / BudgetExceededError: chamar `record_failed(...)` e comitar (mesmo no caminho de erro, queremos auditoria do que chegou)
- [ ] `parse_result.flagged` é a lista de linhas inválidas; `flagged_count = len(parse_result.flagged)`. Para `apply_*` do service (delta sync, etc.), as `pending_questions` **não** entram em `flagged_count` (são "pendência de input", não "linha inválida")
- [ ] `apply_spreadsheet_delta` aceita `ingestion_id: UUID | None = None` porque `fixed_expense_template.ingestion_id` é nullable; `apply_invoice_parse` e `apply_statement_parse` exigem `ingestion_id: UUID` porque suas FKs são obrigatórias. Todos propagam para colunas relevantes.

**Tests (unit)**

- [ ] `test_ingestion_log_post_init_validations`
- [ ] `test_validation_status_enum_values`

**Tests (integration)**

- [ ] `test_repository_insert_assigns_id`
- [ ] `test_repository_find_by_id`
- [ ] `test_repository_list_recent_orders_desc`
- [ ] `test_service_record_calculates_status_ok` — `parsed_count=10, flagged_count=0` → `validation_status=ok`
- [ ] `test_service_record_calculates_status_partial` — `parsed_count=10, flagged_count=2` → `validation_status=partial`
- [ ] `test_service_record_calculates_status_failed_when_parsed_zero` — `parsed_count=0, flagged_count=0` → `failed`
- [ ] `test_service_record_calculates_status_failed_when_parsed_zero_even_with_flagged` — `parsed_count=0, flagged_count=5` → `failed` (decisão: nada parseado é falha total mesmo com flagged > 0; documentar)
- [ ] `test_service_record_reads_llm_model_from_config_when_not_provided` — mock `LLMConfigService.load_or_default` retornando model "gpt-4o-mini"; service preenche
- [ ] `test_service_record_truncates_raw_llm_response` — string 10000 chars → persistida com 8000 + `... [truncated]`
- [ ] `test_service_record_failed_marks_status_failed`
- [ ] `test_service_does_not_commit`
- [ ] `test_service_caller_commit_persists`
- [ ] `test_file_handler_records_ingestion_log_on_success_path` (integration) — fluxo completo de upload → confirmar → assert `ingestion_log` tem 1 row + entries criados têm `ingestion_id` referenciando essa row
- [ ] `test_file_handler_records_ingestion_log_failed_on_pdf_image` — `PdfImageError` → `validation_status=failed` em `ingestion_log`; 0 entries criados
- [ ] `test_file_handler_records_ingestion_log_failed_on_unknown_file`
- [ ] `pytest tests/unit/ingestion/audit tests/integration/ingestion/audit` passa
- [ ] `ruff check polaris tests` passa

**Convenções**

- [ ] Domain mínimo (CRUD); Mapper + Repository + Service
- [ ] Service não comita
- [ ] Logs em inglês

---

## Fora do Escopo

- **Coluna `error_message`** no schema — `record_failed` loga via `loguru` mas não persiste mensagem de erro na tabela. Adicionar coluna seria migration nova; deixamos para iteração futura quando UX exigir
- **Tools / CLI de consulta** ao `ingestion_log` — futura feature de observabilidade (provavelmente bloco 1.8)
- **Ligação 1:1 entre `ingestion_log` e `llm_usage`** — a feature 12 já registra cada chamada LLM separadamente; correlação por timestamp + role + model é boa o bastante. Adicionar FK explícita seria redundante
- **Captura automática de `raw_llm_response`** dos parsers — fora; parsers não expõem; passar manualmente quando relevante (e.g., debug)
- **Retenção / purge** de `ingestion_log` antigo — fora do MVP; tabela cresce indefinidamente
- **Compressão / gzip** do `raw_llm_response` — fora; truncamento simples é suficiente
