# Tasks — Feature 19: parser_spreadsheet

## Antes de Começar

Leia antes de escrever qualquer linha:

- `.specs/features/19_parser_spreadsheet/spec.md`
- `CLAUDE.md`:
  - "Convenções de código / Pydantic v2 obrigatório" e "Decimal pra valores monetários"
  - "DDD incremental — orchestration/adapter slice (`ingestion/`) só ganha service.py + entidade mínima"
- `.specs/prd.md` [§5.1.1 Entrada de gastos fixos](../../prd.md#511-entrada-de-gastos-fixos--lista-mestra) — fonte primária; validações obrigatórias do output
- `.specs/prd.md` [§9.1 Onboarding](../../prd.md#91-onboarding-inicial--primeiro-upload-da-planilha) — fluxo do consumidor
- `polaris/llm/structured.py` (feature 14) — `structured_output`, `StructuredOutputError`
- `polaris/llm/factory.py` (feature 10) — `get_llm`
- `polaris/ingestion/file_classifier.py` (feature 18) — caller invoca este parser **depois** que o classificador retornar `fixed_expenses_spreadsheet`
- `.specs/notes.md` — "Heavy deps no dev local" (precisa `pandas`, `openpyxl`, `odfpy` no ambiente de teste)

Não ler:

- Specs 22 (delta sync) — consumidora desta feature; trabalho dela
- Specs 29-31 (classificação de categoria) — outra fronteira

---

## Plano de Execução

TDD aplica. Lógica determinística (pandas IO + validação) e LLM mockado. Três grupos:

- **Grupo 1 — testes** (sequencial, **pausa para aprovação**): integration tests cobrindo CSV/XLSX/ODS, validações locais, propagação de erro LLM.
- **Grupo 2 — IO + validação** (paralelo com Grupo 3): `_spreadsheet_io.py` + esqueleto + validação local em `spreadsheet.py`.
- **Grupo 3 — LLM parse** (paralelo com Grupo 2): `_spreadsheet_llm.py` + branch LLM em `spreadsheet.py`.

---

### Grupo 1 — Testes (um agente)

**Tarefa:** escrever `tests/integration/ingestion/test_parser_spreadsheet.py` cobrindo todos os critérios — sem implementar.

1. Imports e fixtures:
   ```python
   from decimal import Decimal
   from pathlib import Path
   from unittest.mock import MagicMock, patch

   import pytest
   from openpyxl import Workbook

   from polaris.ingestion.parsers import (
       ParsedFixedExpenseRow,
       SpreadsheetParseError,
       SpreadsheetParseResult,
       parse_spreadsheet,
   )
   from polaris.llm import BudgetExceededError, StructuredOutputError


   @pytest.fixture
   def fixtures_dir() -> Path:
       return Path(__file__).parent / "parser_fixtures"


   def _llm_output(rows: list[dict]) -> MagicMock:
       """Build a mock _LLMParseOutput-like object."""
       out = MagicMock()
       out.rows = [MagicMock(**r) for r in rows]
       return out
   ```

   Fixtures de arquivo em `tests/integration/ingestion/parser_fixtures/`:
   - `header_simple.csv` — `descricao;valor;vencimento\naluguel;2500;10\nacademia;120;5`
   - `header_reordered.csv` — `vencimento,descricao,valor\n10,aluguel,2500`
   - `header_extra_columns.csv` — `descricao;valor;vencimento;categoria;obs\naluguel;2500;10;moradia;principal`
   - `no_header.csv` — `aluguel;2500;10\nacademia;120;5`
   - `empty.csv` — vazio (0 bytes)
   - `header_only.csv` — `descricao;valor;vencimento` (sem rows)

2. Casos a cobrir:

   - `test_parse_simple_csv_with_header`:
     ```python
     mock_out = _llm_output([
         {"description": "aluguel", "due_day": 10, "value": Decimal("2500")},
         {"description": "academia", "due_day": 5, "value": Decimal("120")},
     ])
     with patch("polaris.ingestion.parsers._spreadsheet_llm.llm_parse_rows", return_value=mock_out):
         result = parse_spreadsheet(path=fixtures_dir / "header_simple.csv", original_name="g.csv")
     assert len(result.rows) == 2
     assert result.flagged == []
     assert result.total_input_rows == 2
     assert result.rows[0].description == "aluguel"
     assert result.rows[0].value == Decimal("2500")
     ```

   - `test_parse_csv_columns_in_different_order` — análogo

   - `test_parse_csv_with_extra_columns` — colunas extras ignoradas (LLM mock retorna shape correto)

   - `test_parse_csv_no_header` — LLM identifica via posição

   - `test_parse_xlsx_via_openpyxl`:
     ```python
     wb = Workbook()
     ws = wb.active
     ws.append(["description", "value", "due_day"])
     ws.append(["aluguel", 2500, 10])
     p = tmp_path / "g.xlsx"
     wb.save(p)
     mock_out = _llm_output([{"description": "aluguel", "due_day": 10, "value": Decimal("2500")}])
     with patch("polaris.ingestion.parsers._spreadsheet_llm.llm_parse_rows", return_value=mock_out):
         result = parse_spreadsheet(path=p, original_name="g.xlsx")
     assert len(result.rows) == 1
     ```

   - `test_parse_ods_via_odf` — `pytest.importorskip("odf")`; análogo XLSX

   - `test_parse_value_with_currency_prefix`:
     ```python
     mock_out = _llm_output([{"description": "aluguel", "due_day": 10, "value": "R$ 2.500,00"}])
     ```
     Após validação local, vira `Decimal("2500.00")`.

   - `test_parse_value_with_invalid_string_flags_row`:
     ```python
     mock_out = _llm_output([{"description": "aluguel", "due_day": 10, "value": "abc"}])
     # → flagged com reason="invalid_value"
     ```

   - `test_parse_invalid_due_day_flags_row` — `due_day=45`

   - `test_parse_due_day_zero_flags_row` — `due_day=0`

   - `test_parse_negative_value_flags_row` — `value=Decimal("-100")`

   - `test_parse_zero_value_flags_row` — `value=Decimal("0")`

   - `test_parse_empty_description_flags_row` — `description="   "`

   - `test_parse_empty_csv_raises`:
     ```python
     with pytest.raises(SpreadsheetParseError, match="empty"):
         parse_spreadsheet(path=fixtures_dir / "empty.csv", original_name="x.csv")
     ```

   - `test_parse_header_only_csv_raises_or_empty` — define-se: 0 rows + `total_input_rows=0` é considerado "empty"; deve levantar `SpreadsheetParseError`

   - `test_parse_unsupported_extension_raises` — `.txt` → `SpreadsheetParseError("unsupported extension")`

   - `test_parse_llm_returns_empty_rows` — `mock_out.rows = []` → `result.rows = []` (não levanta)

   - `test_parse_llm_propagates_structured_output_error`:
     ```python
     with patch("polaris.ingestion.parsers._spreadsheet_llm.llm_parse_rows",
                side_effect=StructuredOutputError("x", attempts=3, last_error=None, schema=object)):
         with pytest.raises(StructuredOutputError):
             parse_spreadsheet(...)
     ```

   - `test_parse_llm_propagates_budget_exceeded`

   - `test_parse_total_input_rows_reflects_dataframe_length`

   - `test_parse_session_owned_locally_when_not_passed` — fixture `integration_db_session`; mockar LLM mas deixar callback rodar; verificar `select(LLMUsageModel).count() == 1`

   - `test_dataframe_to_sample_truncates_long_input` — DataFrame com 100 linhas; chamar `dataframe_to_sample` direto; assert `<= 6000` chars + `[truncated]`

   - `test_parse_logs_flagged_rows` — sink loguru autouse; capturar `WARNING` por linha flagged

3. **Parar após criar testes.** Aguardar aprovação.

---

### Grupo 2 — IO + Validação (um agente, paralelo com Grupo 3, após aprovação)

**Tarefa:** implementar `_spreadsheet_io.py` e a parte estrutural de `spreadsheet.py` (validação local pós-LLM e empacotamento).

1. `polaris/ingestion/parsers/__init__.py` (re-exports — alvos finais):
   ```python
   from polaris.ingestion.parsers.spreadsheet import (
       ParsedFixedExpenseRow,
       SpreadsheetParseError,
       SpreadsheetParseResult,
       parse_spreadsheet,
   )

   __all__ = [
       "ParsedFixedExpenseRow",
       "SpreadsheetParseError",
       "SpreadsheetParseResult",
       "parse_spreadsheet",
   ]
   ```

2. `polaris/ingestion/parsers/_spreadsheet_io.py`:
   ```python
   from pathlib import Path

   import pandas as pd

   _MAX_SAMPLE_ROWS = 30
   _MAX_SAMPLE_CHARS = 6000


   def read_tabular(path: Path) -> pd.DataFrame:
       suffix = path.suffix.lower()
       if suffix == ".csv":
           df = pd.read_csv(path, sep=None, engine="python", dtype=str, keep_default_na=False)
       elif suffix == ".xlsx":
           df = pd.read_excel(path, dtype=str, engine="openpyxl")
       elif suffix == ".ods":
           df = pd.read_excel(path, dtype=str, engine="odf")
       else:
           from polaris.ingestion.parsers.spreadsheet import SpreadsheetParseError
           raise SpreadsheetParseError(f"unsupported extension {suffix}")
       df.columns = [str(c).strip() for c in df.columns]
       return df


   def dataframe_to_sample(df: pd.DataFrame) -> str:
       head = df.head(_MAX_SAMPLE_ROWS)
       text = head.to_csv(index=False, sep=";")
       remaining = max(0, len(df) - _MAX_SAMPLE_ROWS)
       if remaining > 0:
           text += f"\n... ({remaining} more rows truncated)"
       if len(text) > _MAX_SAMPLE_CHARS:
           # cortar no fim de linha mais próximo
           cut = text.rfind("\n", 0, _MAX_SAMPLE_CHARS)
           cut = cut if cut > 0 else _MAX_SAMPLE_CHARS
           text = text[:cut] + "\n... [truncated]"
       return text
   ```

3. `polaris/ingestion/parsers/spreadsheet.py` (versão Grupo 2; Grupo 3 estende):
   ```python
   from decimal import Decimal, InvalidOperation
   from pathlib import Path
   from typing import Literal

   from loguru import logger
   from pydantic import BaseModel, Field
   from sqlalchemy.orm import Session

   from polaris.db.engine import get_session
   from polaris.ingestion.parsers._spreadsheet_io import dataframe_to_sample, read_tabular


   class SpreadsheetParseError(Exception):
       pass


   class ParsedFixedExpenseRow(BaseModel):
       description: str
       due_day: int = Field(..., ge=1, le=31)
       value: Decimal
       raw_row: dict[str, str] = {}


   class SpreadsheetParseResult(BaseModel):
       rows: list[ParsedFixedExpenseRow]
       flagged: list[dict]
       total_input_rows: int


   _NUM_PATTERN_REPLACE = (("R$", ""), ("r$", ""), ("$", ""), ("USD", ""))


   def _coerce_value(raw) -> Decimal | None:
       if isinstance(raw, Decimal):
           return raw
       s = str(raw).strip()
       for needle, repl in _NUM_PATTERN_REPLACE:
           s = s.replace(needle, repl)
       s = s.strip()
       # 2.500,00 → 2500.00
       if s.count(",") == 1 and (s.count(".") == 0 or s.rfind(",") > s.rfind(".")):
           s = s.replace(".", "").replace(",", ".")
       try:
           return Decimal(s)
       except (InvalidOperation, ValueError):
           return None


   def _validate_row(row) -> tuple[ParsedFixedExpenseRow | None, dict | None]:
       desc = (row.description or "").strip()
       if not desc:
           return None, {"raw_row": row.model_dump() if hasattr(row, "model_dump") else dict(row.__dict__),
                         "reason": "empty_description", "field": "description"}
       try:
           dd = int(row.due_day)
       except (TypeError, ValueError):
           return None, {"raw_row": ..., "reason": "invalid_due_day", "field": "due_day"}
       if not 1 <= dd <= 31:
           return None, {"raw_row": ..., "reason": "invalid_due_day", "field": "due_day"}
       coerced = _coerce_value(row.value)
       if coerced is None:
           return None, {"raw_row": ..., "reason": "invalid_value", "field": "value"}
       if coerced <= 0:
           return None, {"raw_row": ..., "reason": "invalid_value", "field": "value"}
       return ParsedFixedExpenseRow(description=desc, due_day=dd, value=coerced), None


   def parse_spreadsheet(
       *, path: Path, original_name: str | None, session: Session | None = None,
   ) -> SpreadsheetParseResult:
       df = read_tabular(path)
       if len(df) == 0:
           raise SpreadsheetParseError(f"spreadsheet is empty: no data rows in {original_name}")
       logger.info("parser_spreadsheet: read {} rows from {}", len(df), original_name)
       sample = dataframe_to_sample(df)

       # branch LLM — Grupo 3 implementa
       raise NotImplementedError("LLM parse pending — see Group 3")
   ```

**Convenções:**

- `Decimal` em todos os campos monetários
- Validação local **independente** do LLM — não confiar que o LLM respeita o schema (já é validado pelo `structured_output`, mas regras de negócio extras são aqui)
- Logs em inglês

---

### Grupo 3 — LLM Parser (um agente, paralelo com Grupo 2, após aprovação)

**Tarefa:** implementar `_spreadsheet_llm.py` e o branch LLM em `spreadsheet.py`.

1. `polaris/ingestion/parsers/_spreadsheet_llm.py`:
   ```python
   from decimal import Decimal

   from langchain_core.messages import HumanMessage, SystemMessage
   from loguru import logger
   from pydantic import BaseModel, Field
   from sqlalchemy.orm import Session

   from polaris.llm import structured_output
   from polaris.llm.factory import get_llm


   _SYSTEM_PROMPT = """You are a parser for a personal-finance spreadsheet of fixed monthly expenses.

   The user uploaded a spreadsheet in free format. Identify rows that represent fixed monthly bills.
   For each valid bill row, extract exactly three fields:
   - description: short name (e.g. "Aluguel", "Internet", "Academia")
   - due_day: integer 1..31 — day of month when the bill is due
   - value: positive decimal — base monthly value

   Skip:
   - Header rows / column titles
   - Subtotal or total rows (anything containing 'total', 'subtotal' across columns)
   - Rows with missing description, missing value, or missing due day

   Tolerate:
   - Columns in any order
   - Headers in pt-BR or en-US (descrição/value/vencimento etc.)
   - Extra columns (ignore them)
   - Currency prefix in value (R$, $)

   Return rows as JSON array via the structured output. If no valid rows, return empty array.
   """


   class _LLMParsedRow(BaseModel):
       description: str
       due_day: int
       value: Decimal | str  # accept either; validation in caller


   class _LLMParseOutput(BaseModel):
       rows: list[_LLMParsedRow]


   def llm_parse_rows(
       *, sample: str, original_name: str | None, session: Session,
   ) -> _LLMParseOutput:
       chat = get_llm("parser_spreadsheet", session=session)
       human = (
           f"Original filename: {original_name or '<unknown>'}\n\n"
           f"Spreadsheet content:\n{sample}"
       )
       messages = [SystemMessage(content=_SYSTEM_PROMPT), HumanMessage(content=human)]
       result = structured_output(chat, _LLMParseOutput, messages, max_retries=2)
       logger.info(
           "parser_spreadsheet: LLM returned {} candidate rows for {}",
           len(result.rows), original_name,
       )
       return result
   ```

2. Atualizar `polaris/ingestion/parsers/spreadsheet.py` para integrar o branch LLM:
   ```python
   from polaris.ingestion.parsers._spreadsheet_llm import llm_parse_rows


   def parse_spreadsheet(...) -> SpreadsheetParseResult:
       df = read_tabular(path)
       if len(df) == 0:
           raise SpreadsheetParseError(f"spreadsheet is empty: no data rows in {original_name}")
       logger.info("parser_spreadsheet: read {} rows from {}", len(df), original_name)
       sample = dataframe_to_sample(df)

       owns_session = session is None
       effective_session = session if session is not None else get_session().__enter__()
       try:
           llm_output = llm_parse_rows(sample=sample, original_name=original_name, session=effective_session)
           if owns_session:
               effective_session.commit()
       except Exception:
           if owns_session:
               effective_session.rollback()
           raise
       finally:
           if owns_session:
               effective_session.close()

       valid: list[ParsedFixedExpenseRow] = []
       flagged: list[dict] = []
       for raw in llm_output.rows:
           row, flag = _validate_row(raw)
           if row is not None:
               valid.append(row)
           else:
               # popular raw_row do flag — manter shape consistente
               flag["raw_row"] = raw.model_dump() if hasattr(raw, "model_dump") else {}
               logger.warning(
                   "parser_spreadsheet: row flagged: reason={} field={} raw={}",
                   flag["reason"], flag.get("field"), flag["raw_row"],
               )
               flagged.append(flag)
       logger.info(
           "parser_spreadsheet: parsed {} valid rows, {} flagged from {}",
           len(valid), len(flagged), original_name,
       )
       return SpreadsheetParseResult(rows=valid, flagged=flagged, total_input_rows=len(df))
   ```

3. Validar:
   - `pytest tests/integration/ingestion/test_parser_spreadsheet.py -v` — todos passam
   - `pytest` (suíte completa) passa
   - `ruff check polaris tests` passa

**Convenções obrigatórias:**

- **Não confiar cegamente no LLM** — `_validate_row` re-aplica todas as regras de [§5.1.1](../../prd.md#511-entrada-de-gastos-fixos--lista-mestra)
- **Pydantic v2** em todos os schemas; `Decimal` em valores monetários
- **`function_role = "parser_spreadsheet"`** — alinhado com `llm_usage`
- Padrão `owns_session` (feature 10)

---

## Condição de Conclusão

- Todos os critérios de aceitação do `spec.md` satisfeitos.
- `pytest tests/integration/ingestion/test_parser_spreadsheet.py` passa.
- `pytest` (suíte completa) passa.
- `ruff check polaris tests` passa.
- Atualizar `.specs/state.md`: setar `19_parser_spreadsheet` para `concluida`.
- Registrar em `.specs/notes.md`:
  - Validação local pós-LLM cobre o caso "LLM gerou shape válido por Pydantic mas viola regra de negócio (due_day=45)" — sempre que parser/classifier futuros aceitarem output do LLM sobre dados do usuário, repetir esse padrão.
  - `pandas.read_csv(sep=None, engine="python")` resolve auto-detecção de `,` vs. `;`. Em casos extremos (TSV) talvez precise outro engine — adicionar fixture quando aparecer.
  - `value` Decimal aceita formatos pt-BR (`2.500,00`) e en-US (`2500.00`) via `_coerce_value` — usar mesmo helper em parsers de fatura/extrato (features 20/21) ao invés de duplicar.
