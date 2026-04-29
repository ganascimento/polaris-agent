from loguru import logger
from sqlalchemy.orm import Session

from polaris.classification._llm_classifier import FewShotExample
from polaris.classification._normalization import normalize_description
from polaris.classification.repository import TransactionCategoryCacheRepository
from polaris.classification.service import ClassificationResult, TransactionClassifier


class CachedTransactionClassifier:
    def __init__(
        self,
        session: Session,
        *,
        inner: TransactionClassifier | None = None,
    ) -> None:
        self.session = session
        self.inner = inner or TransactionClassifier(session)
        self.repo = TransactionCategoryCacheRepository(session)

    def classify(
        self,
        description: str,
        *,
        few_shot: list[FewShotExample] | None = None,
    ) -> ClassificationResult:
        normalized = normalize_description(description)
        if not normalized:
            return self.inner.classify(description, few_shot=few_shot)

        hit = self.repo.get(normalized)
        if hit is not None:
            self.repo.increment_hit(normalized)
            source_label = f"cache_{hit.source.value}"
            logger.info(
                "transaction_classifier: cache hit for {!r} → {} (source={})",
                normalized,
                hit.category.value,
                source_label,
            )
            return ClassificationResult(
                category=hit.category,
                confidence="high",
                description_normalized=normalized,
                source=source_label,  # "cache_llm" or "cache_user_correction"
            )

        result = self.inner.classify(description, few_shot=few_shot)
        if result.source == "llm":
            self.repo.upsert_llm(normalized, result.category)
        return result
