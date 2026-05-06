from __future__ import annotations

from typing import Literal

from langchain_core.messages import HumanMessage, SystemMessage
from loguru import logger
from pydantic import BaseModel
from sqlalchemy.orm import Session

from polaris.ingestion.file_classifier import FileCategory
from polaris.llm import structured_output, with_today
from polaris.llm.factory import get_llm

_SYSTEM_PROMPT = (
    "You are a file type classifier for a personal finance assistant.\n"
    "Categorize the uploaded file into exactly one of:\n"
    "- fixed_expenses_spreadsheet — a spreadsheet listing recurring monthly bills "
    "with description, value, due day\n"
    "- bank_statement — a checking-account statement with date, description, "
    "value, balance\n"
    "- credit_card_invoice — a credit-card invoice, often with installment "
    "markers like 3/12\n"
    "- unknown — none of the above\n\n"
    "Examples:\n"
    '1. "descricao;valor;vencimento\\naluguel;2500;10" -> fixed_expenses_spreadsheet\n'
    '2. "data;histórico;valor;saldo\\n01/04;PIX;100;1000" -> bank_statement\n'
    '3. "FATURA NUBANK ... NOTEBOOK 3/12 R$ 250" -> credit_card_invoice\n'
    "4. random text -> unknown\n"
)

_SAMPLE_LIMIT = 2000


class _LLMClassifierOutput(BaseModel):
    category: FileCategory
    confidence: Literal["low", "medium", "high"]


def _truncate_sample(text: str) -> str:
    if len(text) <= _SAMPLE_LIMIT:
        return text
    return text[:_SAMPLE_LIMIT] + "... [truncated]"


def llm_classify(
    *,
    sample_text: str,
    original_name: str | None,
    session: Session,
) -> _LLMClassifierOutput:
    chat = get_llm("file_classifier", session=session)
    human = (
        f"Original filename: {original_name or '<unknown>'}\n\n"
        f"File sample:\n{_truncate_sample(sample_text)}"
    )
    messages = [SystemMessage(content=with_today(_SYSTEM_PROMPT)), HumanMessage(content=human)]
    result = structured_output(chat, _LLMClassifierOutput, messages, max_retries=2)
    logger.info(
        "file classifier: LLM decided {} (confidence={}) for {}",
        result.category.value,
        result.confidence,
        original_name,
    )
    return result
