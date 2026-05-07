from sqlalchemy.orm import Session

from polaris.classification._cached_classifier import CachedTransactionClassifier
from polaris.classification._few_shot import build_few_shot
from polaris.classification.repository import TransactionCategoryCacheRepository
from polaris.classification.service import ClassificationResult
from polaris.infra.config import get_settings


class FewShotEnabledClassifier:
    def __init__(
        self,
        session: Session,
        *,
        inner: CachedTransactionClassifier | None = None,
        k: int | None = None,
    ) -> None:
        self.session = session
        self.inner = inner or CachedTransactionClassifier(session)
        self.repo = TransactionCategoryCacheRepository(session)
        self.k = k if k is not None else get_settings().classifier_few_shot_k

    def classify(self, description: str) -> ClassificationResult:
        few_shot = build_few_shot(self.repo, k=self.k)
        return self.inner.classify(description, few_shot=few_shot)
