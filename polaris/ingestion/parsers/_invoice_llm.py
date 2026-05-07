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

from polaris.infra.llm import structured_output, with_today
from polaris.infra.llm.factory import get_llm

_SYSTEM_PROMPT = """Parse Brazilian credit-card invoice PDF text.

Return header plus purchase lines. Header:
- last_four_digits: 4 digits or null
- reference_month: YYYY-MM
- closing_date, due_date: YYYY-MM-DD or null
- total_value: positive invoice total or null

Line:
- description: short name; remove installment markers/junk
- value: positive decimal for this installment only
- installment_current/installments_total: integers; at-sight = 1/1
- last_installment_month: YYYY-MM of final installment
- raw_description: exact source line

Skip totals/subtotals, fees/interest, payments/refunds/credits, headers.
Installment markers include 3/12, _PARC 03/12, (3 de 12), PARC 03/12.
At-sight: last_installment_month = reference_month. If no purchases, lines=[].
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
