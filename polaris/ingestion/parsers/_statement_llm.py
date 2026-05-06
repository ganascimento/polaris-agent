"""LLM stage of `parse_statement`.

Pydantic schemas here are deliberately permissive (`value: Decimal | str`,
`occurred_at: str`) because the LLM occasionally returns currency-formatted
strings or assorted datetime shapes even when the schema asks for stricter
types. The caller (`statement.py::_validate_transaction`) re-coerces and
re-validates each row locally.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Literal

from langchain_core.messages import HumanMessage, SystemMessage
from loguru import logger
from pydantic import BaseModel
from sqlalchemy.orm import Session

from polaris.llm import structured_output, with_today
from polaris.llm.factory import get_llm

_SYSTEM_PROMPT = """You are a parser for a Brazilian bank account statement.

Identify the bank (Nubank, Itaú, Bradesco, Santander, Caixa, Banco do Brasil,
or null) and extract every transaction line.

Per transaction:
- occurred_at: ISO 8601 datetime "YYYY-MM-DDTHH:MM:SS". If the source provides
  only a date, use 00:00:00 for the time.
- value: positive decimal for inflows (PIX received, deposit, salary, transfer
  in), negative decimal for outflows (boletos, debits, transfer out, fees,
  IOF). NEVER zero.
- description: short normalized name
- raw_description: original unmodified text from the line
- external_id: bank-provided unique ID (null if not present; Nubank often
  provides, Itaú typically does not)
- pending: true if the line is marked "pendente" / "aguardando" /
  "em processamento"

Skip:
- Balance lines, period totals, headers, page footers
- Empty lines

Return an empty `transactions` array when no transactions are found.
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
    *,
    content: str,
    content_kind: Literal["pdf_text", "csv_text"],
    original_name: str | None,
    bank_hint: str | None,
    session: Session,
) -> _LLMStatementOutput:
    """Run the LLM parse stage. Caller owns the session lifecycle."""
    chat = get_llm("parser_statement", session=session)
    human = (
        f"Original filename: {original_name or '<unknown>'}\n"
        f"Content kind: {content_kind}\n"
        f"Bank hint (heuristic): {bank_hint or 'unknown'}\n\n"
        f"Statement content:\n{_truncate(content)}"
    )
    messages = [
        SystemMessage(content=with_today(_SYSTEM_PROMPT)),
        HumanMessage(content=human),
    ]
    result = structured_output(chat, _LLMStatementOutput, messages, max_retries=2)
    logger.info(
        "parser_statement: LLM returned bank={} {} transactions for {}",
        result.bank_name,
        len(result.transactions),
        original_name,
    )
    return result
