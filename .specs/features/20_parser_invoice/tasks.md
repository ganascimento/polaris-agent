# Tasks — Feature 20: parser_invoice

## Antes de Começar

Leia antes de escrever qualquer linha:

- `.specs/features/20_parser_invoice/spec.md`
- `CLAUDE.md`:
  - "Convenções de código / Pydantic v2", "Decimal pra monetários"
  - "DDD incremental — orchestration/adapter slice tem só `service.py` (+ entidade mínima se persistir)"
- `.specs/prd.md` [§5.1.5 Fatura do cartão de crédito](../../prd.md#515-fatura-do-cartão-de-crédito) — fonte primária; campos extraídos, validações
- `.specs/prd.md` [§5.1.6](../../prd.md#516-classificação-e-roteamento-do-arquivo-recebido) — entrada do parser no fluxo completo (`credit_card_invoice`)
- `.specs/schema.md` [`credit_card_invoice`](../../schema.md#credit_card_invoice), [`credit_card_purchase`](../../schema.md#credit_card_purchase), [`credit_card_invoice_line`](../../schema.md#credit_card_invoice_line)
- `polaris/ingestion/_pdf.py` — `extract_pdf_text`; criar/extrair aqui se ainda não existir
- `polaris/ingestion/parsers/spreadsheet.py` (se já existir) — `_coerce_value` deve ser refatorado para usar `_value_coerce.coerce_decimal`
- `polaris/llm/structured.py` (feature 14)
- `polaris/llm/factory.py` (feature 10)
- `polaris/cards/` (slice DDD exemplar) — saber o que existe; **mas esta feature não persiste**, então não toca nada lá
- `.specs/notes.md` — entrada sobre `_coerce_value`, se existir: refatoração para `_value_coerce.py` reutilizável

Não ler:

- Spec 23 (matching) — consumidora, trabalho dela
- Spec 50 (invoice_closing_job)
- Spec 35 (`tools_cards`)

---

## Plano de Execução

TDD aplica. PDF mockado (sem `pdftotext` real); LLM mockado. Quatro grupos:

- **Grupo 1 — testes** (sequencial, **pausa para aprovação**): integration tests cobrindo todas as variações.
- **Grupo 2 — coerção utilitária** (paralelo com Grupo 3 e 4): `_value_coerce.py` com `coerce_decimal`, `coerce_date`, `coerce_year_month`. Se `parser_spreadsheet` já existir, refatorar para consumi-lo. Testes unitários.
- **Grupo 3 — heurística + esqueleto** (paralelo com 2 e 4): `_invoice_heuristics.py` + esqueleto de `invoice.py` sem branch LLM.
- **Grupo 4 — LLM parser + integração** (paralelo com 2 e 3): `_invoice_llm.py` + branch LLM no `invoice.py` + integração final.

Os 3 grupos paralelos finalizam o módulo; merge é trivial porque cada um tem arquivos diferentes.

---

### Grupo 1 — Testes (um agente)

**Tarefa:** escrever `tests/integration/ingestion/test_parser_invoice.py` cobrindo todos os critérios do spec — sem implementar.

1. Imports e fixtures:
   ```python
   from datetime import date
   from decimal import Decimal
   from pathlib import Path
   from unittest.mock import MagicMock, patch

   import pytest

   from polaris.ingestion.parsers import (
       InvoiceParseError,
       ParsedInvoiceHeader,
       ParsedInvoiceLine,
       parse_invoice,
   )
   from polaris.llm import BudgetExceededError, StructuredOutputError


   def _llm_invoice_output(*, header: dict, lines: list[dict]) -> MagicMock:
       out = MagicMock()
       out.header = MagicMock(**header)
       out.lines = [MagicMock(**l) for l in lines]
       return out
   ```

2. Casos a cobrir (cada um vira um `def test_...`). Lista no spec acima é a fonte; estruturar cada teste em 3 fases (arrange — patch `extract_pdf_text` e `llm_parse_invoice`; act — chamar `parse_invoice`; assert — checar `header`/`lines`/`flagged`).

3. Para tests de helpers (`coerce_decimal`, `coerce_date`, `coerce_year_month`, `detect_last_four_digits`):
   - Criar `tests/unit/ingestion/test_value_coerce.py` (unit, sem DB) — Grupo 2 vai cobrir
   - Criar `tests/unit/ingestion/test_invoice_heuristics.py` — Grupo 3 vai cobrir
   - Os testes de `parse_invoice` ficam em `tests/integration/ingestion/test_parser_invoice.py`

4. **Parar após criar testes.** Aguardar aprovação.

---

### Grupo 2 — Coerção utilitária (um agente, paralelo com 3 e 4, após aprovação)

**Tarefa:** implementar `polaris/ingestion/parsers/_value_coerce.py` e refatorar consumidores existentes para usá-lo.

1. `polaris/ingestion/parsers/_value_coerce.py`:
   ```python
   from datetime import date, datetime
   from decimal import Decimal, InvalidOperation


   _CURRENCY_TOKENS = ("R$", "r$", "$", "USD", "usd")


   def coerce_decimal(raw) -> Decimal | None:
       if isinstance(raw, Decimal):
           return raw
       if raw is None:
           return None
       s = str(raw).strip()
       for tok in _CURRENCY_TOKENS:
           s = s.replace(tok, "")
       s = s.strip()
       if not s:
           return None
       # Detect pt-BR vs en-US
       if s.count(",") == 1 and (s.count(".") == 0 or s.rfind(",") > s.rfind(".")):
           # pt-BR: 2.500,00
           s = s.replace(".", "").replace(",", ".")
       elif s.count(",") >= 1 and s.count(".") == 1 and s.rfind(".") > s.rfind(","):
           # en-US: 2,500.00
           s = s.replace(",", "")
       try:
           return Decimal(s)
       except (InvalidOperation, ValueError):
           return None


   def coerce_date(raw) -> date | None:
       if isinstance(raw, date) and not isinstance(raw, datetime):
           return raw
       if isinstance(raw, datetime):
           return raw.date()
       if raw is None:
           return None
       s = str(raw).strip()
       for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%Y/%m/%d"):
           try:
               return datetime.strptime(s, fmt).date()
           except ValueError:
               continue
       # ISO datetime?
       try:
           return datetime.fromisoformat(s).date()
       except ValueError:
           return None


   def coerce_year_month(raw) -> str | None:
       if raw is None:
           return None
       s = str(raw).strip()
       # Already YYYY-MM
       if len(s) == 7 and s[4] == "-" and s[:4].isdigit() and s[5:].isdigit():
           return s
       for fmt in ("%m/%Y", "%m-%Y", "%Y/%m", "%Y-%m"):
           try:
               return datetime.strptime(s, fmt).strftime("%Y-%m")
           except ValueError:
               continue
       d = coerce_date(s)
       if d is not None:
           return d.strftime("%Y-%m")
       return None
   ```

2. Refatorar `polaris/ingestion/parsers/spreadsheet.py`, se já existir:
   - Substituir `_coerce_value` interno por `from polaris.ingestion.parsers._value_coerce import coerce_decimal`
   - Remover `_NUM_PATTERN_REPLACE`/`_coerce_value` locais
   - Validar que `tests/integration/ingestion/test_parser_spreadsheet.py` continua passando

3. `tests/unit/ingestion/test_value_coerce.py`:
   ```python
   from datetime import date
   from decimal import Decimal

   import pytest

   from polaris.ingestion.parsers._value_coerce import (
       coerce_date,
       coerce_decimal,
       coerce_year_month,
   )


   class TestCoerceDecimal:
       def test_pt_br_format(self):
           assert coerce_decimal("2.500,00") == Decimal("2500.00")
       def test_en_us_format(self):
           assert coerce_decimal("2,500.00") == Decimal("2500.00")
       def test_currency_prefix_pt_br(self):
           assert coerce_decimal("R$ 250,50") == Decimal("250.50")
       def test_currency_prefix_en_us(self):
           assert coerce_decimal("$ 250.50") == Decimal("250.50")
       def test_already_decimal(self):
           assert coerce_decimal(Decimal("100")) == Decimal("100")
       def test_invalid_returns_none(self):
           assert coerce_decimal("abc") is None
       def test_empty_returns_none(self):
           assert coerce_decimal("") is None
       def test_none_returns_none(self):
           assert coerce_decimal(None) is None


   class TestCoerceDate:
       @pytest.mark.parametrize("input,expected", [
           ("2026-05-15", date(2026,5,15)),
           ("15/05/2026", date(2026,5,15)),
           ("15-05-2026", date(2026,5,15)),
           ("2026/05/15", date(2026,5,15)),
       ])
       def test_formats(self, input, expected):
           assert coerce_date(input) == expected
       def test_invalid_returns_none(self):
           assert coerce_date("abc") is None
       def test_already_date(self):
           assert coerce_date(date(2026,1,1)) == date(2026,1,1)


   class TestCoerceYearMonth:
       @pytest.mark.parametrize("input,expected", [
           ("2026-05", "2026-05"),
           ("05/2026", "2026-05"),
           ("05-2026", "2026-05"),
           ("2026/05", "2026-05"),
           ("2026-05-15", "2026-05"),
           ("15/05/2026", "2026-05"),
       ])
       def test_formats(self, input, expected):
           assert coerce_year_month(input) == expected
       def test_invalid(self):
           assert coerce_year_month("abc") is None
   ```

**Validação parcial:** `pytest tests/unit/ingestion/test_value_coerce.py tests/integration/ingestion/test_parser_spreadsheet.py` passa.

---

### Grupo 3 — Heurística + esqueleto (um agente, paralelo com 2 e 4, após aprovação)

**Tarefa:** implementar `polaris/ingestion/parsers/_invoice_heuristics.py` e o esqueleto de `polaris/ingestion/parsers/invoice.py` (sem branch LLM).

1. `polaris/ingestion/parsers/_invoice_heuristics.py`:
   ```python
   import re

   from loguru import logger


   _LAST_FOUR_PATTERNS = [
       re.compile(r"\b(?:final|nº)\s*(\d{4})\b", re.IGNORECASE),
       re.compile(r"\*{4,}\s*(\d{4})"),
   ]


   def detect_last_four_digits(text: str) -> str | None:
       candidates: list[str] = []
       for pat in _LAST_FOUR_PATTERNS:
           candidates.extend(pat.findall(text))
       if not candidates:
           return None
       unique = list(dict.fromkeys(candidates))
       if len(unique) > 1:
           logger.warning("parser_invoice: multiple last_four candidates: {}", unique)
       return unique[0]


   _REF_MONTH_PATTERNS = [
       re.compile(r"vencimento[^\d]*\d{2}/(\d{2})/(\d{4})", re.IGNORECASE),
       re.compile(r"refer[eê]ncia[^\d]*(\d{2})/(\d{4})", re.IGNORECASE),
   ]


   def detect_reference_month(text: str) -> str | None:
       for pat in _REF_MONTH_PATTERNS:
           m = pat.search(text)
           if m:
               groups = m.groups()
               if len(groups) == 2:
                   month, year = groups
                   return f"{year}-{month}"
       return None
   ```

2. `polaris/ingestion/parsers/invoice.py` (esqueleto):
   ```python
   from datetime import date
   from decimal import Decimal
   from pathlib import Path

   from loguru import logger
   from pydantic import BaseModel
   from sqlalchemy.orm import Session

   from polaris.db.engine import get_session
   from polaris.ingestion._pdf import extract_pdf_text
   from polaris.ingestion.parsers._invoice_heuristics import detect_last_four_digits, detect_reference_month


   class InvoiceParseError(Exception):
       pass


   class ParsedInvoiceLine(BaseModel):
       description: str
       value: Decimal
       installment_current: int
       installments_total: int
       last_installment_month: str
       raw_description: str


   class ParsedInvoiceHeader(BaseModel):
       last_four_digits: str | None = None
       reference_month: str | None = None
       closing_date: date | None = None
       due_date: date | None = None
       total_value: Decimal | None = None


   class InvoiceParseResult(BaseModel):
       header: ParsedInvoiceHeader
       lines: list[ParsedInvoiceLine]
       flagged: list[dict]
       total_input_lines: int


   def parse_invoice(
       *, path: Path, original_name: str | None, session: Session | None = None,
   ) -> InvoiceParseResult:
       try:
           pdf_text, pages = extract_pdf_text(path)
       except RuntimeError as exc:
           raise InvoiceParseError(f"pdftotext failed: {exc}") from exc
       logger.info(
           "parser_invoice: extracted {} chars across {} pages from {}",
           len(pdf_text), pages, original_name,
       )

       last_four_h = detect_last_four_digits(pdf_text)
       ref_month_h = detect_reference_month(pdf_text)

       # branch LLM — Grupo 4 implementa
       raise NotImplementedError("LLM parse pending — see Group 4")
   ```

3. `tests/unit/ingestion/test_invoice_heuristics.py`:
   ```python
   from polaris.ingestion.parsers._invoice_heuristics import (
       detect_last_four_digits,
       detect_reference_month,
   )


   def test_last_four_via_final():
       assert detect_last_four_digits("FATURA Nubank final 1234") == "1234"

   def test_last_four_via_asterisks():
       assert detect_last_four_digits("**** 5678") == "5678"

   def test_last_four_no_match():
       assert detect_last_four_digits("nada aqui") is None

   def test_last_four_multiple_candidates_logs(caplog):
       result = detect_last_four_digits("final 1234 e **** 5678")
       assert result == "1234"
       # caplog não funciona com loguru direto; usar fixture específica de loguru
       # ver test setup; pode usar `loguru_caplog` fixture customizada

   def test_reference_month_via_vencimento():
       assert detect_reference_month("Vencimento: 15/05/2026") == "2026-05"

   def test_reference_month_via_referencia():
       assert detect_reference_month("Referência 05/2026") == "2026-05"

   def test_reference_month_no_match():
       assert detect_reference_month("nada") is None
   ```

**Validação parcial:** `pytest tests/unit/ingestion/test_invoice_heuristics.py` passa.

---

### Grupo 4 — LLM parser + integração (um agente, paralelo com 2 e 3, após aprovação)

**Tarefa:** implementar `polaris/ingestion/parsers/_invoice_llm.py` e completar `polaris/ingestion/parsers/invoice.py`.

1. `polaris/ingestion/parsers/_invoice_llm.py`:
   ```python
   from decimal import Decimal

   from langchain_core.messages import HumanMessage, SystemMessage
   from loguru import logger
   from pydantic import BaseModel
   from sqlalchemy.orm import Session

   from polaris.llm import structured_output
   from polaris.llm.factory import get_llm


   _SYSTEM_PROMPT = """You are a parser for a Brazilian credit-card invoice (PDF text).

   Extract one header object and one list of purchase lines.

   Header fields:
   - last_four_digits: 4-digit string (or null if absent)
   - reference_month: "YYYY-MM"
   - closing_date: "YYYY-MM-DD" (or null)
   - due_date: "YYYY-MM-DD" (or null)
   - total_value: positive decimal (total invoice amount; or null if not visible)

   Per purchase line:
   - description: short normalized name (drop installment markers and trailing junk)
   - value: positive decimal — value of THIS installment only
   - installment_current: integer — which installment (1 if at sight)
   - installments_total: integer — total installments (1 if at sight)
   - last_installment_month: "YYYY-MM" — month of the LAST installment
   - raw_description: original unmodified text from the PDF line

   Skip:
   - Subtotal / total / fees / interest lines
   - Payment / refund / credit entries
   - Headers and column titles

   Installment markers in pt-BR: "3/12", "_PARC 03/12", "(3 de 12)", "PARC 03/12".
   At-sight purchases: installment_current=1, installments_total=1, last_installment_month=reference_month.

   Return empty `lines` array if no purchases found.
   """

   _MAX_PDF_TEXT = 30000


   class _LLMInvoiceLine(BaseModel):
       description: str
       value: Decimal | str
       installment_current: int | str
       installments_total: int | str
       last_installment_month: str
       raw_description: str


   class _LLMInvoiceHeader(BaseModel):
       last_four_digits: str | None = None
       reference_month: str | None = None
       closing_date: str | None = None
       due_date: str | None = None
       total_value: Decimal | str | None = None


   class _LLMInvoiceOutput(BaseModel):
       header: _LLMInvoiceHeader
       lines: list[_LLMInvoiceLine]


   def _truncate(text: str) -> str:
       if len(text) <= _MAX_PDF_TEXT:
           return text
       return text[:_MAX_PDF_TEXT] + "... [truncated]"


   def llm_parse_invoice(
       *, pdf_text: str, original_name: str | None, session: Session,
   ) -> _LLMInvoiceOutput:
       chat = get_llm("parser_invoice", session=session)
       human = (
           f"Original filename: {original_name or '<unknown>'}\n\n"
           f"Invoice PDF text:\n{_truncate(pdf_text)}"
       )
       messages = [SystemMessage(content=_SYSTEM_PROMPT), HumanMessage(content=human)]
       result = structured_output(chat, _LLMInvoiceOutput, messages, max_retries=2)
       logger.info(
           "parser_invoice: LLM returned header={{ref={}, last4={}}} and {} lines for {}",
           result.header.reference_month, result.header.last_four_digits,
           len(result.lines), original_name,
       )
       return result
   ```

2. Completar `polaris/ingestion/parsers/invoice.py`:
   ```python
   from polaris.ingestion.parsers._invoice_llm import llm_parse_invoice
   from polaris.ingestion.parsers._value_coerce import (
       coerce_date,
       coerce_decimal,
       coerce_year_month,
   )


   def _validate_line(raw, ref_month: str | None) -> tuple[ParsedInvoiceLine | None, dict | None]:
       desc = (raw.description or "").strip()
       if not desc:
           return None, {"reason": "empty_description", "field": "description", "raw_line": raw.model_dump()}
       value = coerce_decimal(raw.value)
       if value is None or value <= 0:
           return None, {"reason": "invalid_value", "field": "value", "raw_line": raw.model_dump()}
       try:
           inst_total = int(raw.installments_total)
       except (TypeError, ValueError):
           return None, {"reason": "invalid_installments_total", "field": "installments_total", "raw_line": raw.model_dump()}
       if inst_total < 1:
           return None, {"reason": "invalid_installments_total", "field": "installments_total", "raw_line": raw.model_dump()}
       try:
           inst_curr = int(raw.installment_current)
       except (TypeError, ValueError):
           return None, {"reason": "invalid_installment", "field": "installment_current", "raw_line": raw.model_dump()}
       if not 1 <= inst_curr <= inst_total:
           return None, {"reason": "invalid_installment", "field": "installment_current", "raw_line": raw.model_dump()}
       last_im = coerce_year_month(raw.last_installment_month)
       if last_im is None:
           return None, {"reason": "inconsistent_last_installment", "field": "last_installment_month", "raw_line": raw.model_dump()}

       if ref_month is not None:
           # expected last_installment_month = ref_month + (inst_total - inst_curr)
           ry, rm = map(int, ref_month.split("-"))
           offset = inst_total - inst_curr
           ey = ry + (rm - 1 + offset) // 12
           em = (rm - 1 + offset) % 12 + 1
           expected = f"{ey:04d}-{em:02d}"
           if last_im != expected:
               return None, {"reason": "inconsistent_last_installment", "field": "last_installment_month",
                             "raw_line": raw.model_dump()}

       return ParsedInvoiceLine(
           description=desc,
           value=value,
           installment_current=inst_curr,
           installments_total=inst_total,
           last_installment_month=last_im,
           raw_description=raw.raw_description or desc,
       ), None


   def parse_invoice(...) -> InvoiceParseResult:
       # Grupo 3 código (extract_pdf_text + heurísticas)

       owns_session = session is None
       effective_session = session if session is not None else get_session().__enter__()
       try:
           llm_out = llm_parse_invoice(pdf_text=pdf_text, original_name=original_name, session=effective_session)
           if owns_session:
               effective_session.commit()
       except Exception:
           if owns_session:
               effective_session.rollback()
           raise
       finally:
           if owns_session:
               effective_session.close()

       # Merge heurística vs LLM no header
       last_four = last_four_h or llm_out.header.last_four_digits
       if last_four_h is not None and llm_out.header.last_four_digits is not None and last_four != llm_out.header.last_four_digits:
           logger.warning(
               "parser_invoice: last_four mismatch heuristic={} llm={}, using heuristic",
               last_four_h, llm_out.header.last_four_digits,
           )
       reference_month = coerce_year_month(llm_out.header.reference_month) or ref_month_h
       if reference_month is None:
           logger.warning("parser_invoice: reference_month missing in {}", original_name)
       header = ParsedInvoiceHeader(
           last_four_digits=last_four,
           reference_month=reference_month,
           closing_date=coerce_date(llm_out.header.closing_date),
           due_date=coerce_date(llm_out.header.due_date),
           total_value=coerce_decimal(llm_out.header.total_value),
       )

       valid: list[ParsedInvoiceLine] = []
       flagged: list[dict] = []
       for raw in llm_out.lines:
           line, flag = _validate_line(raw, reference_month)
           if line is not None:
               valid.append(line)
           else:
               logger.warning(
                   "parser_invoice: line flagged: reason={} field={} raw={}",
                   flag["reason"], flag.get("field"), flag.get("raw_line", {}).get("raw_description", ""),
               )
               flagged.append(flag)

       logger.info(
           "parser_invoice: parsed header (card={}, ref={}) and {} lines ({} flagged) from {}",
           header.last_four_digits, header.reference_month,
           len(valid), len(flagged), original_name,
       )
       return InvoiceParseResult(header=header, lines=valid, flagged=flagged, total_input_lines=len(llm_out.lines))
   ```

3. Atualizar `polaris/ingestion/parsers/__init__.py`:
   ```python
   from polaris.ingestion.parsers.invoice import (
       InvoiceParseError,
       InvoiceParseResult,
       ParsedInvoiceHeader,
       ParsedInvoiceLine,
       parse_invoice,
   )
   from polaris.ingestion.parsers.spreadsheet import (
       ParsedFixedExpenseRow,
       SpreadsheetParseError,
       SpreadsheetParseResult,
       parse_spreadsheet,
   )

   __all__ = [
       # spreadsheet
       "ParsedFixedExpenseRow", "SpreadsheetParseError", "SpreadsheetParseResult", "parse_spreadsheet",
       # invoice
       "InvoiceParseError", "InvoiceParseResult", "ParsedInvoiceHeader", "ParsedInvoiceLine", "parse_invoice",
   ]
   ```

4. Validar:
   - `pytest tests/integration/ingestion/test_parser_invoice.py -v` passa
   - `pytest tests/integration/ingestion/test_parser_spreadsheet.py -v` continua passando (refactor de `_value_coerce`)
   - `pytest` (suíte completa) passa
   - `ruff check polaris tests` passa

**Convenções obrigatórias:**

- Pydantic v2; `Decimal`/`date` quando apropriado
- Heurística vence LLM em `last_four_digits` quando ambos presentes
- `function_role = "parser_invoice"`
- Padrão `owns_session`

---

## Condição de Conclusão

- Todos os critérios de aceitação do `spec.md` satisfeitos.
- `pytest tests/integration/ingestion/test_parser_invoice.py` passa.
- `pytest tests/unit/ingestion/test_value_coerce.py` passa.
- `pytest tests/unit/ingestion/test_invoice_heuristics.py` passa.
- `pytest` (suíte completa) passa.
- `ruff check polaris tests` passa.
- Atualizar `.specs/state.md`: `20_parser_invoice` → `concluida`.
- Registrar em `.specs/notes.md`:
  - Helper `_value_coerce` agora é compartilhado entre features 19, 20, 21 — qualquer parser novo consome de lá em vez de reimplementar
  - Heurística sobrepõe LLM em `last_four_digits` (decisão consciente — número é determinístico no PDF)
  - Validação `last_installment_month` vs. `reference_month + offset` é estrita (tolerância 0); se `reference_month` for `None`, validação é pulada e linhas vão direto pra `valid` (feature 23 lida com a ambiguidade ao matchear)
