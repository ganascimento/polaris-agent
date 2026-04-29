from __future__ import annotations

from decimal import Decimal

from langchain_core.messages import HumanMessage, SystemMessage
from loguru import logger
from pydantic import BaseModel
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
- Headers in pt-BR or en-US (descricao/description/value/valor/vencimento/due_day etc.)
- Extra columns (ignore them)
- Currency prefix in value (R$, $, USD)

Return rows as a JSON array via the structured output. If no valid rows are found, return an
empty array.
"""


class _LLMParsedRow(BaseModel):
    description: str
    due_day: int
    # Accept either Decimal or string — caller re-validates locally because the
    # LLM occasionally returns strings like "R$ 2.500,00".
    value: Decimal | str


class _LLMParseOutput(BaseModel):
    rows: list[_LLMParsedRow]


def llm_parse_rows(
    *,
    sample: str,
    original_name: str | None,
    session: Session,
) -> _LLMParseOutput:
    """Run the LLM parse stage. Caller owns the session lifecycle."""
    chat = get_llm("parser_spreadsheet", session=session)
    human = f"Original filename: {original_name or '<unknown>'}\n\nSpreadsheet content:\n{sample}"
    messages = [
        SystemMessage(content=_SYSTEM_PROMPT),
        HumanMessage(content=human),
    ]
    result = structured_output(chat, _LLMParseOutput, messages, max_retries=2)
    logger.info(
        "parser_spreadsheet: LLM returned {} candidate rows for {}",
        len(result.rows),
        original_name,
    )
    return result
