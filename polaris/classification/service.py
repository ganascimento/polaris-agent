from dataclasses import dataclass
from typing import Literal

from langchain_core.messages import HumanMessage, SystemMessage
from loguru import logger
from sqlalchemy.orm import Session

from polaris.classification._llm_classifier import (
    FewShotExample,
    _LLMClassifierOutput,
    build_human_prompt,
    build_system_prompt,
)
from polaris.classification._normalization import normalize_description
from polaris.classification.taxonomy import TransactionCategory
from polaris.infra.llm import StructuredOutputError, get_llm, structured_output, with_today


@dataclass(frozen=True)
class ClassificationResult:
    category: TransactionCategory
    confidence: Literal["low", "medium", "high"]
    description_normalized: str
    source: Literal["llm", "fallback", "cache_llm", "cache_user_correction"]


class TransactionClassifier:
    def __init__(self, session: Session) -> None:
        self.session = session

    def classify(
        self,
        description: str,
        *,
        few_shot: list[FewShotExample] | None = None,
    ) -> ClassificationResult:
        normalized = normalize_description(description)
        if not normalized:
            logger.info("transaction_classifier: empty description; defaulting to other")
            return ClassificationResult(
                category=TransactionCategory.other,
                confidence="low",
                description_normalized="",
                source="fallback",
            )

        logger.info(
            "transaction_classifier: classifying {!r} (few_shot={})",
            normalized,
            len(few_shot or []),
        )

        system = with_today(build_system_prompt())
        human = build_human_prompt(normalized, few_shot=few_shot)
        messages = [SystemMessage(content=system), HumanMessage(content=human)]

        chat = get_llm("transaction_classifier", session=self.session)
        try:
            output = structured_output(chat, _LLMClassifierOutput, messages, max_retries=2)
        except StructuredOutputError as exc:
            logger.warning(
                "transaction_classifier: schema validation failed after retries; "
                "falling back to other ({}): {}",
                normalized,
                exc,
            )
            return ClassificationResult(
                category=TransactionCategory.other,
                confidence="low",
                description_normalized=normalized,
                source="fallback",
            )

        logger.info(
            "transaction_classifier: classified {!r} → {} (confidence={}, source=llm)",
            normalized,
            output.category.value,
            output.confidence,
        )
        return ClassificationResult(
            category=output.category,
            confidence=output.confidence,
            description_normalized=normalized,
            source="llm",
        )
