# Feature 21 — parser_statement

## Objetivo

Entregar o parser de extrato bancário (PDF ou CSV) que produz uma lista normalizada de transações no shape de [`bank_transaction`](../../schema.md#bank_transaction): `occurred_at`, `value` (com sinal: positivo = entrada, negativo = saída), `description`, `raw_description`, `external_id` (quando o banco fornece). Esta feature alimenta a feature [`24_statement_entry_matching`](../24_statement_entry_matching/spec.md), que faz o casamento contra `fixed_expense_entry` em aberto e a deduplicação.

Pipeline conforme [PRD §5.1.4](../../prd.md#514-extrato-bancário):

1. **Extração**:
   - PDF → `extract_pdf_text` via helper compartilhado `polaris/ingestion/_pdf.py` (criar/extrair aqui se ainda não existir).
   - CSV → `pandas.read_csv(sep=None, engine="python", dtype=str)` via helper compartilhado `_spreadsheet_io.read_tabular` (criar/extrair aqui se ainda não existir).
2. **Heurística leve** detecta o **banco** quando possível (regex em cabeçalho/marca: `Itaú`, `Nubank`, `Bradesco`, `Santander`, `Caixa`, `BB`). Resultado entra no LLM como `bank_hint` (não condiciona lógica especializada — é só context para o LLM ser mais preciso).
3. **LLM com structured output** lê o conteúdo (texto PDF ou CSV serializado) e devolve:
   - `bank_name` (string ou null) — confirmação/refinamento da heurística
   - `transactions: list[ParsedTransaction]`
4. **Validações locais** rejeitam (`flagged`) linhas com `value == 0`, `description` vazia, datetime inválido. Quando o extrato fornece **só data** (sem hora), preenche `occurred_at` com hora `00:00` ([PRD §5.1.4](../../prd.md#514-extrato-bancário) explicitamente prevê esse fallback).

**Status pendente → efetivada:** o parser **não** decide isso — devolve a transação como veio. A correlação (mesmo `external_id` ou mesmo `(occurred_at, value, description)`) é responsabilidade do dedup na feature 24.

**Identificação do banco quando ausente:** se `bank_name` ficar `None`, o parser **não** levanta erro — apenas reporta. Quem decide perguntar no chat é o orquestrador via feature [`25_ingestion_inline_confirmation`](../25_ingestion_inline_confirmation/spec.md). Mantém a fronteira limpa.

Esta feature **não** persiste em `bank_transaction` nem `ingestion_log`, **não** classifica categoria (feature 29), **não** deduplica (feature 24).

Destrava: feature 24.

---

## Referência nos Specs

- CLAUDE.md: "Convenções de código / Pydantic v2", "Decimal pra monetários"
- prd.md: [§5.1.4 Extrato bancário](../../prd.md#514-extrato-bancário) — fonte primária; trade-off de hora `00:00`; identificação do banco; dedup por timestamp + valor + descrição
- prd.md: [§5.1.6 Classificação e roteamento](../../prd.md#516-classificação-e-roteamento-do-arquivo-recebido) — entrada
- prd.md: [§9.2](../../prd.md#92-ingestão-recorrente--fatura-ou-extrato-mensal) — fluxo
- schema.md: [`bank_transaction`](../../schema.md#bank_transaction) — destino final (feature 24); campos `occurred_at`, `value`, `description`, `raw_description`, `external_id`
- schema.md: [`llm_usage.function_role = "parser_statement"`](../../schema.md#llm_usage)
- use_cases.md: §3 ("Upload de extrato bancário", "Auto-identificação do banco; fallback no chat se não identificar")

---

## Arquivos Envolvidos

**Criar:**

- `polaris/ingestion/parsers/statement.py`:
  - `class ParsedTransaction(BaseModel)`: `occurred_at: datetime`, `value: Decimal` (com sinal), `description: str`, `raw_description: str`, `external_id: str | None`, `pending: bool` (informativo; LLM detecta marcadores `pendente`/`aguardando`)
  - `class StatementParseResult(BaseModel)`: `bank_name: str | None`, `transactions: list[ParsedTransaction]`, `flagged: list[dict]`, `total_input_lines: int`
  - `class StatementParseError(Exception)` — falha estrutural
  - `def parse_statement(*, path: Path, mime_type: str | None, original_name: str | None, session: Session | None = None) -> StatementParseResult`
- `polaris/ingestion/parsers/_statement_llm.py`:
  - `class _LLMTransaction(BaseModel)`: aceita `occurred_at: str` (será coagido), `value: Decimal | str`, `description: str`, `raw_description: str`, `external_id: str | None = None`, `pending: bool = False`
  - `class _LLMStatementOutput(BaseModel)`: `bank_name: str | None = None`, `transactions: list[_LLMTransaction]`
  - `def llm_parse_statement(*, content: str, content_kind: Literal["pdf_text" | "csv_text"], original_name: str | None, bank_hint: str | None, session: Session) -> _LLMStatementOutput`
- `polaris/ingestion/parsers/_statement_heuristics.py`:
  - `def detect_bank_name(text: str) -> str | None`: regex case-insensitive em ordem de specificidade (`Nubank`, `Itaú|Itau`, `Bradesco`, `Santander`, `Caixa Econ[oô]mica`, `Banco do Brasil|BB`)
- `polaris/ingestion/parsers/_value_coerce.py` — adicionar `coerce_datetime(raw, *, default_time_zero: bool = True) -> datetime | None`; criar o módulo se ainda não existir
- `tests/integration/ingestion/test_parser_statement.py`
- `tests/unit/ingestion/test_statement_heuristics.py`

**Modificar:**

- `polaris/ingestion/parsers/__init__.py` — re-exportar `parse_statement`, `ParsedTransaction`, `StatementParseResult`, `StatementParseError`

---

## Critérios de Aceitação

**Extração**

- [ ] `parse_statement` aceita `.pdf`, `.csv`, `.ofx` **não** suportado (`StatementParseError("unsupported extension")`)
- [ ] PDF → `extract_pdf_text(path)`; falha → `StatementParseError(f"pdftotext failed: ...")`
- [ ] CSV → reusa/cria `read_tabular`; converte para `df.to_csv(index=False, sep=";")` para virar texto único enviado ao LLM
- [ ] Limite de tamanho do texto enviado ao LLM: **40 000 chars** (extratos podem ter centenas de transações; uma única página tem entre 30-60 transações). Truncar com `... [truncated]`

**Heurística de banco**

- [ ] `detect_bank_name` retorna canonical name `"Nubank" | "Itaú" | "Bradesco" | "Santander" | "Caixa" | "Banco do Brasil"` ou `None`
- [ ] Múltiplos matches → primeiro vence; loga `warning("parser_statement: multiple bank candidates: {}", candidates)`
- [ ] Resultado vai como `bank_hint` no human prompt do LLM

**LLM parse**

- [ ] System prompt em inglês instrui:
  - Extrair `bank_name` (canonical: Nubank/Itaú/Bradesco/Santander/Caixa/Banco do Brasil/null)
  - Para cada transação:
    - `occurred_at`: ISO 8601 datetime (`YYYY-MM-DDTHH:MM:SS`); se a fonte fornece **apenas data**, usar hora `00:00:00`
    - `value`: decimal **com sinal** — positivo se entrada (PIX recebido, depósito, salário, transferência IN), negativo se saída (boleto, débito, transferência OUT, taxa, IOF)
    - `description`: descrição normalizada
    - `raw_description`: texto original da linha sem normalização
    - `external_id`: ID único da transação fornecido pelo banco (Nubank fornece; Itaú em geral não); `null` se não disponível
    - `pending`: `true` se a linha está marcada como "pendente"/"aguardando"/"em processamento"
  - Pular: linhas de saldo, totais, headers de período
- [ ] `function_role = "parser_statement"`; `structured_output(... max_retries=2)`
- [ ] `StructuredOutputError` propaga; `BudgetExceededError` propaga

**Validação local**

- [ ] `value` coagido por `coerce_decimal`; suporta sinal explícito (`-100`, `+100`); falha → flagged `invalid_value`; `value == 0` → flagged `zero_value`
- [ ] `description` strip; vazio → flagged `empty_description`
- [ ] `occurred_at` coagido por `coerce_datetime`:
  - Aceita `YYYY-MM-DDTHH:MM:SS`, `YYYY-MM-DD HH:MM:SS`, `YYYY-MM-DD` (com fallback `00:00:00`), `DD/MM/YYYY HH:MM`, `DD/MM/YYYY`
  - Falha → flagged `invalid_datetime`
- [ ] `external_id` strip; vazio → `None` (não flagged — campo opcional)
- [ ] `pending` default `False`

**Contrato `parse_statement`**

- [ ] Assinatura: `parse_statement(*, path: Path, mime_type: str | None, original_name: str | None, session: Session | None = None) -> StatementParseResult`
- [ ] Pipeline: detect_kind (`pdf` vs. `csv`) → extract content → `detect_bank_name` (heurística) → `llm_parse_statement` (passa `bank_hint`) → validação → empacota
- [ ] `bank_name` final = LLM se LLM retornou; senão heurística; senão `None`
- [ ] Logs:
  - `info("parser_statement: extracted {} chars from {} ({})", len(content), original_name, kind)`
  - `info("parser_statement: parsed bank={} {} transactions ({} flagged) from {}", bank, n, n_flagged, original_name)`
  - `warning("parser_statement: line flagged: reason={} field={} raw={}", reason, field, raw_desc)`
- [ ] Padrão `owns_session` (feature 10)

**Tests (integration)**

- [ ] `test_parse_csv_statement_minimal`:
  ```python
  csv_text = "data;histórico;valor;saldo\n2026-04-15;PIX recebido João;100,00;1100,00\n2026-04-16;Boleto Conta Luz;-150,00;950,00"
  # write to tmp_path
  with patch("polaris.ingestion.parsers._statement_llm.llm_parse_statement", return_value=...):
      result = parse_statement(path=p, mime_type="text/csv", original_name="x.csv")
  assert result.bank_name in {None, "Itaú", ...}
  assert len(result.transactions) == 2
  assert result.transactions[0].value == Decimal("100.00")
  assert result.transactions[1].value == Decimal("-150.00")
  ```
- [ ] `test_parse_pdf_statement_via_pdftotext` — patch `extract_pdf_text` retornando texto fake; LLM mock; resultado correto
- [ ] `test_parse_statement_only_date_uses_00_00` — LLM devolve `occurred_at="2026-04-15"` → resultado tem `occurred_at = datetime(2026,4,15,0,0,0)`
- [ ] `test_parse_statement_full_datetime_preserves_time` — `2026-04-15T10:30:00` → preserva
- [ ] `test_parse_statement_bank_name_via_heuristic_when_llm_null` — LLM mock devolve `bank_name=None`; texto contém `"Nubank"` → resultado `bank_name="Nubank"`
- [ ] `test_parse_statement_bank_name_llm_overrides_heuristic` — LLM devolve `"Itaú"`, heurística pega `"Nubank"` → resultado é `"Itaú"` (LLM tem visão global; heurística é fallback)
- [ ] `test_parse_statement_bank_name_none_when_neither_detect` — LLM `null`, heurística não pega → `bank_name=None`; **não** levanta erro
- [ ] `test_parse_statement_external_id_when_provided` — LLM devolve `external_id="abc-123"` → preservado
- [ ] `test_parse_statement_external_id_empty_string_becomes_none` — LLM devolve `external_id=""` → resultado tem `None`
- [ ] `test_parse_statement_pending_flag_preserved` — LLM devolve `pending=True` → preservado
- [ ] `test_parse_statement_zero_value_flags_line` — value=0 → flagged
- [ ] `test_parse_statement_invalid_datetime_flags_line` — LLM devolve `occurred_at="invalid"` → flagged `invalid_datetime`
- [ ] `test_parse_statement_empty_description_flags_line`
- [ ] `test_parse_statement_negative_value_treated_as_outflow` — `value=Decimal("-50")` é válido; preservado com sinal
- [ ] `test_parse_statement_unsupported_extension_raises` — `.ofx` → `StatementParseError`
- [ ] `test_parse_statement_pdftotext_failure_raises` — `extract_pdf_text` levanta → `StatementParseError`
- [ ] `test_parse_statement_llm_propagates_structured_output_error`
- [ ] `test_parse_statement_llm_propagates_budget_exceeded`
- [ ] `test_parse_statement_truncates_long_input` — texto com 50000 chars → human prompt ≤ 40000 + `[truncated]`
- [ ] `test_parse_statement_session_owned_locally_when_not_passed`
- [ ] `test_detect_bank_name_nubank` — regex hits "Nubank"
- [ ] `test_detect_bank_name_multiple_logs_warning`
- [ ] `test_coerce_datetime_iso_format`
- [ ] `test_coerce_datetime_date_only_uses_00_00`
- [ ] `test_coerce_datetime_dd_mm_yyyy`
- [ ] `pytest tests/integration/ingestion/test_parser_statement.py` passa
- [ ] `pytest tests/unit/ingestion/test_statement_heuristics.py` passa
- [ ] `ruff check polaris tests` passa

**Convenções**

- [ ] Pydantic v2; `Decimal` para `value`; `datetime` (com tz-naive aceito; o banco em geral não fornece TZ) para `occurred_at`
- [ ] LLM mockado em testes
- [ ] Sem `print`; só `loguru`

---

## Fora do Escopo

- **Persistência em `bank_transaction`** — feature [`24_statement_entry_matching`](../24_statement_entry_matching/spec.md). Aqui só extraímos.
- **Dedup** (`external_id` ou `(occurred_at, value, description)`) — feature 24.
- **Match débito → `fixed_expense_entry`** (preencher `entry_id` + marcar `paid_at`) — feature 24.
- **Classificação de categoria** — feature 29.
- **Pergunta no chat por banco não detectado** — feature 25.
- **Suporte a OFX/QFX/MT940** — fora; PRD limita a CSV/PDF.
- **Parsing de saldos / cabeçalhos do extrato** — fora; só transações importam para o sistema.
- **Detecção de moeda** — assume-se BRL no MVP (PRD não menciona multi-moeda).
- **Tradução de strings** — feature 42; parser não fala com usuário.
