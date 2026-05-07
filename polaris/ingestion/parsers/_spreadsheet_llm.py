from __future__ import annotations

from decimal import Decimal

from langchain_core.messages import HumanMessage, SystemMessage
from loguru import logger
from pydantic import BaseModel
from sqlalchemy.orm import Session

from polaris.infra.llm import structured_output, with_today
from polaris.infra.llm.factory import get_llm

_SYSTEM_PROMPT = """Parse a free-form recurring-expense spreadsheet.

Extract rows the user pays month after month, even when value varies; value is a baseline.
Include rent/condo/financing/loans/school, utilities, subscriptions, recurring card bills,
recurring groceries/tolls, monthly taxes/accounting.

Each row:
- description: short bill name
- due_day: 1..31; if missing use 1, never skip only because due_day is absent
- value: positive decimal from the sheet; for variable bills use representative baseline

Skip only headers, total/subtotal rows, income rows, empty descriptions, non-positive values.
Tolerate any column order, pt-BR/en-US headers, description+value only, extra columns, currency.
If uncertain whether recurring, include it; user can disable/correct later. If none, rows=[].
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
        SystemMessage(content=with_today(_SYSTEM_PROMPT)),
        HumanMessage(content=human),
    ]
    result = structured_output(chat, _LLMParseOutput, messages, max_retries=2)
    logger.info(
        "parser_spreadsheet: LLM returned {} candidate rows for {}",
        len(result.rows),
        original_name,
    )
    return result
