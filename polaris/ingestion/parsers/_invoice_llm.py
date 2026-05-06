"""LLM stage of `parse_invoice`.

Pydantic schemas here are deliberately permissive (Decimal | str, int | str)
because the LLM occasionally returns currency-formatted strings even when the
schema asks for Decimal. The caller (`invoice.py::_validate_line`) re-coerces
and re-validates each line locally.
"""

from __future__ import annotations

from decimal import Decimal

from langchain_core.messages import HumanMessage, SystemMessage
from loguru import logger
from pydantic import BaseModel
from sqlalchemy.orm import Session

from polaris.llm import structured_output, with_today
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
At-sight purchases: installment_current=1, installments_total=1, and
last_installment_month equals reference_month.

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
    *,
    pdf_text: str,
    original_name: str | None,
    session: Session,
) -> _LLMInvoiceOutput:
    """Run the LLM parse stage. Caller owns the session lifecycle."""
    chat = get_llm("parser_invoice", session=session)
    human = (
        f"Original filename: {original_name or '<unknown>'}\n\n"
        f"Invoice PDF text:\n{_truncate(pdf_text)}"
    )
    messages = [
        SystemMessage(content=with_today(_SYSTEM_PROMPT)),
        HumanMessage(content=human),
    ]
    result = structured_output(chat, _LLMInvoiceOutput, messages, max_retries=2)
    logger.info(
        "parser_invoice: LLM returned header={{ref={}, last4={}}} and {} lines for {}",
        result.header.reference_month,
        result.header.last_four_digits,
        len(result.lines),
        original_name,
    )
    return result
