from __future__ import annotations

from decimal import Decimal

from langchain_core.messages import HumanMessage, SystemMessage
from loguru import logger
from pydantic import BaseModel
from sqlalchemy.orm import Session

from polaris.llm import structured_output, with_today
from polaris.llm.factory import get_llm

_SYSTEM_PROMPT = """You are a parser for a personal-finance spreadsheet of recurring
monthly expenses.

The user uploaded a spreadsheet in free format. Extract every row that represents a recurring
monthly obligation — anything the user pays month after month, EVEN IF the value varies between
months. The downstream system will treat the value as a baseline and let the user override it
per month.

Recurring obligations include (non-exhaustive):
- Rent, condo fees, financing, loan installments, school fees
- Utilities with variable bills: water, electricity, gas, internet, phone
- Subscriptions: streaming, gym, SaaS, news
- Recurring credit-card payment ("Cartão", "Fatura Nubank") — the monthly bill itself counts
- Recurring purchases: groceries ("Mercado"), tolls ("Sem parar")
- Monthly taxes / accounting fees ("Imposto", "Contabilidade")

For each row extract:
- description: short name (e.g. "Aluguel", "Internet", "Água", "Cartão Nubank")
- due_day: integer 1..31 — day of month when the bill is due. If the spreadsheet has no due-day
  column, use 1 as a placeholder (the user can correct via chat afterwards). Never skip a row
  just because due_day is missing.
- value: positive decimal — the value present in the spreadsheet. For variable bills, treat it
  as a representative baseline; do not drop the row because the value fluctuates.

Skip ONLY:
- Header rows / column titles
- Subtotal or total rows (cells containing 'total', 'subtotal')
- Income rows (e.g. "Entrada de dinheiro", "Salário", "Receita") — these are inflows, not bills
- Rows with empty description or non-positive value

Tolerate:
- Columns in any order
- Headers in pt-BR or en-US (descricao/description/value/valor/vencimento/due_day etc.)
- Spreadsheets with only two columns (description + value) — use due_day=1 default
- Extra columns (ignore them)
- Currency prefix in value (R$, $, USD)

Return rows as a JSON array via the structured output. If no valid rows are found, return an
empty array. Be inclusive: when in doubt whether a row is a recurring obligation, include it —
the user can deactivate or correct it later. Better to over-include than to silently drop a bill.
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
