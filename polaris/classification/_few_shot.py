from polaris.classification._llm_classifier import FewShotExample
from polaris.classification.repository import TransactionCategoryCacheRepository

FEW_SHOT_K_DEFAULT: int = 10


def build_few_shot(
    repo: TransactionCategoryCacheRepository,
    *,
    k: int = FEW_SHOT_K_DEFAULT,
) -> list[FewShotExample]:
    if k < 0:
        raise ValueError(f"k must be >= 0, got {k}")
    if k == 0:
        return []
    entries = repo.find_recent_corrections(limit=k)
    return [
        FewShotExample(
            description=entry.description_normalized,
            category=entry.category,
        )
        for entry in entries
    ]
