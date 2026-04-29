# Tasks — Feature 21: parser_statement

## Antes de Começar

Leia antes de escrever qualquer linha:

- `.specs/features/21_parser_statement/spec.md`
- `CLAUDE.md`: "Convenções de código / Pydantic v2", "Decimal pra monetários"
- `.specs/prd.md` [§5.1.4 Extrato bancário](../../prd.md#514-extrato-bancário) — fonte primária; trade-off `00:00`; dedup por timestamp + valor + description
- `.specs/prd.md` [§9.2 Ingestão recorrente](../../prd.md#92-ingestão-recorrente--fatura-ou-extrato-mensal)
- `.specs/schema.md` [`bank_transaction`](../../schema.md#bank_transaction) — destino final
- `polaris/ingestion/_pdf.py` — `extract_pdf_text`; criar/extrair aqui se ainda não existir
- `polaris/ingestion/parsers/_spreadsheet_io.py` — `read_tabular`; criar/extrair aqui se ainda não existir
- `polaris/ingestion/parsers/_value_coerce.py` — `coerce_decimal`, `coerce_date`; criar/extrair aqui se ainda não existir e **estender** com `coerce_datetime`
- `polaris/llm/structured.py` (feature 14)
- `polaris/llm/factory.py` (feature 10)

Não ler:

- Spec 24 (matching/dedup) — consumidora
- Spec 29 (classificação)

---

## Plano de Execução

TDD aplica. PDF e LLM mockados. Quatro grupos:

- **Grupo 1 — testes** (sequencial, **pausa para aprovação**): unit + integration tests.
- **Grupo 2 — `coerce_datetime` + heurística** (paralelo com 3 e 4): adiciona `coerce_datetime` em `_value_coerce.py` e implementa `_statement_heuristics.py`. Unit tests cobrem.
- **Grupo 3 — esqueleto + validação** (paralelo com 2 e 4): `statement.py` esqueleto + `_validate_transaction`.
- **Grupo 4 — LLM parser** (paralelo com 2 e 3): `_statement_llm.py` + integração final em `statement.py`.

---

### Grupo 1 — Testes (um agente)

**Tarefa:** escrever os tests — sem implementar.

1. `tests/unit/ingestion/test_statement_heuristics.py`:
   ```python
   import pytest
   from polaris.ingestion.parsers._statement_heuristics import detect_bank_name


   @pytest.mark.parametrize("text,expected", [
       ("Extrato Nubank — abr/2026", "Nubank"),
       ("ITAÚ Personnalité", "Itaú"),
       ("Banco Bradesco S.A.", "Bradesco"),
       ("Santander Via Internet", "Santander"),
       ("Caixa Econômica Federal", "Caixa"),
       ("Banco do Brasil", "Banco do Brasil"),
       ("Banco genérico XYZ", None),
   ])
   def test_detect_bank_name(text, expected):
       assert detect_bank_name(text) == expected


   def test_multiple_candidates_logs_warning(loguru_caplog):
       result = detect_bank_name("Itaú vs. Bradesco")
       assert result in {"Itaú", "Bradesco"}
       # check warning logged
   ```

2. Estender/criar `tests/unit/ingestion/test_value_coerce.py` com classe `TestCoerceDatetime`:
   ```python
   from datetime import datetime
   from polaris.ingestion.parsers._value_coerce import coerce_datetime


   class TestCoerceDatetime:
       def test_iso_full(self):
           assert coerce_datetime("2026-04-15T10:30:00") == datetime(2026,4,15,10,30,0)
       def test_iso_space(self):
           assert coerce_datetime("2026-04-15 10:30:00") == datetime(2026,4,15,10,30,0)
       def test_date_only_uses_zero_time(self):
           assert coerce_datetime("2026-04-15") == datetime(2026,4,15,0,0,0)
       def test_dd_mm_yyyy_with_time(self):
           assert coerce_datetime("15/04/2026 10:30") == datetime(2026,4,15,10,30)
       def test_dd_mm_yyyy_only(self):
           assert coerce_datetime("15/04/2026") == datetime(2026,4,15,0,0,0)
       def test_invalid_returns_none(self):
           assert coerce_datetime("invalid") is None
       def test_already_datetime(self):
           dt = datetime(2026,1,1,12,0)
           assert coerce_datetime(dt) == dt
   ```

3. `tests/integration/ingestion/test_parser_statement.py` — todos os casos do spec. Estrutura:
   ```python
   from datetime import datetime
   from decimal import Decimal
   from pathlib import Path
   from unittest.mock import MagicMock, patch

   import pytest

   from polaris.ingestion.parsers import (
       ParsedTransaction,
       StatementParseError,
       StatementParseResult,
       parse_statement,
   )
   from polaris.llm import BudgetExceededError, StructuredOutputError


   def _llm_statement_output(*, bank_name: str | None, transactions: list[dict]) -> MagicMock:
       out = MagicMock()
       out.bank_name = bank_name
       out.transactions = [MagicMock(**t) for t in transactions]
       return out
   ```

   Cobertura completa dos casos do spec.

4. **Parar após criar testes.** Aguardar aprovação.

---

### Grupo 2 — `coerce_datetime` + heurística (um agente, paralelo com 3 e 4, após aprovação)

**Tarefa:** adicionar `coerce_datetime` em `_value_coerce.py` e implementar `_statement_heuristics.py`.

1. Adicionar em `polaris/ingestion/parsers/_value_coerce.py`:
   ```python
   from datetime import datetime, time


   def coerce_datetime(raw, *, default_time_zero: bool = True) -> datetime | None:
       if isinstance(raw, datetime):
           return raw
       if raw is None:
           return None
       s = str(raw).strip()
       if not s:
           return None
       formats = [
           "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S",
           "%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M",
           "%d/%m/%Y %H:%M:%S", "%d/%m/%Y %H:%M",
       ]
       for fmt in formats:
           try:
               return datetime.strptime(s, fmt)
           except ValueError:
               continue
       d = coerce_date(s)
       if d is not None and default_time_zero:
           return datetime.combine(d, time(0, 0, 0))
       return None
   ```

2. `polaris/ingestion/parsers/_statement_heuristics.py`:
   ```python
   import re
   from loguru import logger

   _BANK_PATTERNS: list[tuple[re.Pattern, str]] = [
       (re.compile(r"\bnubank\b", re.IGNORECASE), "Nubank"),
       (re.compile(r"\bita[uú]\b", re.IGNORECASE), "Itaú"),
       (re.compile(r"\bbradesco\b", re.IGNORECASE), "Bradesco"),
       (re.compile(r"\bsantander\b", re.IGNORECASE), "Santander"),
       (re.compile(r"\bcaixa\s+econ[oô]mica\b|\bcef\b", re.IGNORECASE), "Caixa"),
       (re.compile(r"\bbanco\s+do\s+brasil\b|\bbb\s*s\.?a\.?\b", re.IGNORECASE), "Banco do Brasil"),
   ]


   def detect_bank_name(text: str) -> str | None:
       hits: list[str] = []
       for pat, name in _BANK_PATTERNS:
           if pat.search(text):
               hits.append(name)
       if not hits:
           return None
       if len(set(hits)) > 1:
           logger.warning("parser_statement: multiple bank candidates: {}", hits)
       return hits[0]
   ```

3. Validar:
   - `pytest tests/unit/ingestion/test_value_coerce.py::TestCoerceDatetime tests/unit/ingestion/test_statement_heuristics.py` passa

---

### Grupo 3 — Esqueleto + validação (um agente, paralelo com 2 e 4, após aprovação)

**Tarefa:** implementar `polaris/ingestion/parsers/statement.py` (sem branch LLM; placeholder) e `_validate_transaction`.

1. `polaris/ingestion/parsers/statement.py`:
   ```python
   from datetime import datetime
   from decimal import Decimal
   from pathlib import Path
   from typing import Literal

   import pandas as pd
   from loguru import logger
   from pydantic import BaseModel
   from sqlalchemy.orm import Session

   from polaris.db.engine import get_session
   from polaris.ingestion._pdf import extract_pdf_text
   from polaris.ingestion.parsers._spreadsheet_io import read_tabular
   from polaris.ingestion.parsers._statement_heuristics import detect_bank_name
   from polaris.ingestion.parsers._value_coerce import coerce_datetime, coerce_decimal


   class StatementParseError(Exception):
       pass


   class ParsedTransaction(BaseModel):
       occurred_at: datetime
       value: Decimal
       description: str
       raw_description: str
       external_id: str | None = None
       pending: bool = False


   class StatementParseResult(BaseModel):
       bank_name: str | None
       transactions: list[ParsedTransaction]
       flagged: list[dict]
       total_input_lines: int


   _MAX_CONTENT = 40000


   def _truncate(text: str) -> str:
       if len(text) <= _MAX_CONTENT:
           return text
       return text[:_MAX_CONTENT] + "... [truncated]"


   def _validate_transaction(raw) -> tuple[ParsedTransaction | None, dict | None]:
       desc = (raw.description or "").strip()
       if not desc:
           return None, {"reason": "empty_description", "field": "description", "raw_line": raw.model_dump()}
       value = coerce_decimal(raw.value)
       if value is None:
           return None, {"reason": "invalid_value", "field": "value", "raw_line": raw.model_dump()}
       if value == 0:
           return None, {"reason": "zero_value", "field": "value", "raw_line": raw.model_dump()}
       occurred = coerce_datetime(raw.occurred_at)
       if occurred is None:
           return None, {"reason": "invalid_datetime", "field": "occurred_at", "raw_line": raw.model_dump()}
       ext_id = (raw.external_id or "").strip() if raw.external_id else None
       if not ext_id:
           ext_id = None
       return ParsedTransaction(
           occurred_at=occurred,
           value=value,
           description=desc,
           raw_description=raw.raw_description or desc,
           external_id=ext_id,
           pending=bool(raw.pending),
       ), None


   def _load_content(path: Path, mime_type: str | None) -> tuple[str, Literal["pdf_text", "csv_text"]]:
       suffix = path.suffix.lower()
       if suffix == ".pdf" or mime_type == "application/pdf":
           try:
               text, _ = extract_pdf_text(path)
           except RuntimeError as exc:
               raise StatementParseError(f"pdftotext failed: {exc}") from exc
           return text, "pdf_text"
       if suffix == ".csv" or mime_type in {"text/csv", "application/vnd.ms-excel"}:
           df = read_tabular(path)
           return df.to_csv(index=False, sep=";"), "csv_text"
       raise StatementParseError(f"unsupported extension {suffix}")


   def parse_statement(
       *, path: Path, mime_type: str | None, original_name: str | None,
       session: Session | None = None,
   ) -> StatementParseResult:
       content, kind = _load_content(path, mime_type)
       logger.info(
           "parser_statement: extracted {} chars from {} ({})",
           len(content), original_name, kind,
       )
       bank_hint = detect_bank_name(content)

       # Branch LLM: Grupo 4 implementa
       raise NotImplementedError("LLM parse pending — see Group 4")
   ```

---

### Grupo 4 — LLM parser + integração (um agente, paralelo com 2 e 3, após aprovação)

**Tarefa:** implementar `_statement_llm.py` e completar `statement.py`.

1. `polaris/ingestion/parsers/_statement_llm.py`:
   ```python
   from decimal import Decimal
   from typing import Literal

   from langchain_core.messages import HumanMessage, SystemMessage
   from loguru import logger
   from pydantic import BaseModel
   from sqlalchemy.orm import Session

   from polaris.llm import structured_output
   from polaris.llm.factory import get_llm


   _SYSTEM_PROMPT = """You are a parser for a Brazilian bank account statement.

   Identify the bank (Nubank, Itaú, Bradesco, Santander, Caixa, Banco do Brasil, or null) and extract every transaction line.

   Per transaction:
   - occurred_at: ISO 8601 datetime "YYYY-MM-DDTHH:MM:SS". If the source provides only a date, use 00:00:00 for the time.
   - value: positive decimal for inflows (PIX received, deposit, salary, transfer in), negative decimal for outflows (boletos, debits, transfer out, fees, IOF). NEVER zero.
   - description: short normalized name
   - raw_description: original unmodified text from the line
   - external_id: bank-provided unique ID (null if not present; Nubank often provides, Itaú typically does not)
   - pending: true if the line is marked "pendente" / "aguardando" / "em processamento"

   Skip:
   - Balance lines, period totals, headers, page footers
   - Empty lines
   """

   _MAX_CONTENT = 40000


   class _LLMTransaction(BaseModel):
       occurred_at: str
       value: Decimal | str
       description: str
       raw_description: str
       external_id: str | None = None
       pending: bool = False


   class _LLMStatementOutput(BaseModel):
       bank_name: str | None = None
       transactions: list[_LLMTransaction]


   def _truncate(text: str) -> str:
       if len(text) <= _MAX_CONTENT:
           return text
       return text[:_MAX_CONTENT] + "... [truncated]"


   def llm_parse_statement(
       *, content: str, content_kind: Literal["pdf_text", "csv_text"],
       original_name: str | None, bank_hint: str | None, session: Session,
   ) -> _LLMStatementOutput:
       chat = get_llm("parser_statement", session=session)
       human = (
           f"Original filename: {original_name or '<unknown>'}\n"
           f"Content kind: {content_kind}\n"
           f"Bank hint (heuristic): {bank_hint or 'unknown'}\n\n"
           f"Statement content:\n{_truncate(content)}"
       )
       messages = [SystemMessage(content=_SYSTEM_PROMPT), HumanMessage(content=human)]
       result = structured_output(chat, _LLMStatementOutput, messages, max_retries=2)
       logger.info(
           "parser_statement: LLM returned bank={} {} transactions for {}",
           result.bank_name, len(result.transactions), original_name,
       )
       return result
   ```

2. Completar `polaris/ingestion/parsers/statement.py`:
   ```python
   from polaris.ingestion.parsers._statement_llm import llm_parse_statement


   def parse_statement(...) -> StatementParseResult:
       # Grupo 3 código

       owns_session = session is None
       effective_session = session if session is not None else get_session().__enter__()
       try:
           llm_out = llm_parse_statement(
               content=content, content_kind=kind,
               original_name=original_name, bank_hint=bank_hint, session=effective_session,
           )
           if owns_session:
               effective_session.commit()
       except Exception:
           if owns_session:
               effective_session.rollback()
           raise
       finally:
           if owns_session:
               effective_session.close()

       bank_final = llm_out.bank_name or bank_hint

       valid: list[ParsedTransaction] = []
       flagged: list[dict] = []
       for raw in llm_out.transactions:
           tx, flag = _validate_transaction(raw)
           if tx is not None:
               valid.append(tx)
           else:
               logger.warning(
                   "parser_statement: line flagged: reason={} field={} raw={}",
                   flag["reason"], flag.get("field"),
                   flag.get("raw_line", {}).get("raw_description", ""),
               )
               flagged.append(flag)

       logger.info(
           "parser_statement: parsed bank={} {} transactions ({} flagged) from {}",
           bank_final, len(valid), len(flagged), original_name,
       )
       return StatementParseResult(
           bank_name=bank_final,
           transactions=valid,
           flagged=flagged,
           total_input_lines=len(llm_out.transactions),
       )
   ```

3. Atualizar `polaris/ingestion/parsers/__init__.py`:
   ```python
   from polaris.ingestion.parsers.statement import (
       ParsedTransaction,
       StatementParseError,
       StatementParseResult,
       parse_statement,
   )

   __all__ = [
       # ... existentes
       "ParsedTransaction", "StatementParseError", "StatementParseResult", "parse_statement",
   ]
   ```

4. Validar:
   - `pytest tests/integration/ingestion/test_parser_statement.py -v` passa
   - `pytest tests/integration/ingestion/test_parser_invoice.py` continua passando
   - `pytest tests/integration/ingestion/test_parser_spreadsheet.py` continua passando
   - `pytest` (suíte completa) passa
   - `ruff check polaris tests` passa

**Convenções obrigatórias:**

- Pydantic v2; `Decimal`/`datetime` apropriadamente
- LLM mockado em testes
- `function_role = "parser_statement"`
- `value` carrega sinal — positivo entrada, negativo saída

---

## Condição de Conclusão

- Todos os critérios de aceitação do `spec.md` satisfeitos.
- `pytest tests/integration/ingestion/test_parser_statement.py` passa.
- `pytest tests/unit/ingestion/test_statement_heuristics.py` passa.
- `pytest tests/unit/ingestion/test_value_coerce.py::TestCoerceDatetime` passa.
- `pytest` (suíte completa) passa.
- `ruff check polaris tests` passa.
- Atualizar `.specs/state.md`: `21_parser_statement` → `concluida`.
- Registrar em `.specs/notes.md`:
  - Fallback `00:00` em `coerce_datetime` é deliberado (PRD §5.1.4); duas transações iguais no mesmo dia colapsam — feature 24 considerará isso na dedup
  - LLM tem precedência sobre heurística em `bank_name` (visão global do conteúdo); o oposto vale em `last_four_digits` da fatura (heurística determinística)
  - `pending` é informativo apenas — feature 24 decide o que fazer (provavelmente persistir mas marcar)
  - Limite de 40000 chars no conteúdo enviado ao LLM acomoda extratos de ~300-500 transações; acima disso, transações além do limite são descartadas pelo LLM (já truncadas no input). Documentar isso para usuários com extratos muito longos.
