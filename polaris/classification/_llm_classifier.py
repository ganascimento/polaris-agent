from typing import Literal

from pydantic import BaseModel, ConfigDict

from polaris.classification.taxonomy import (
    TransactionCategory,
    category_descriptions,
)


class _LLMClassifierOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    category: TransactionCategory
    confidence: Literal["low", "medium", "high"]


class FewShotExample(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    description: str
    category: TransactionCategory


def build_system_prompt() -> str:
    lines = [
        "You are a transaction classifier for a personal finance assistant.",
        "Given a transaction description, classify it into exactly one of the categories below.",
        "",
        "Categories:",
    ]
    for cat, desc in category_descriptions().items():
        lines.append(f"- {cat.value}: {desc}")
    lines += [
        "",
        "Rules:",
        "1. The taxonomy is flat — no subcategories.",
        "2. `debt_and_interest` is reserved for the cost of debt itself "
        "(interest on revolving credit, late fees, bank charges). "
        "Installment purchases are classified by the nature of the purchase, "
        "not by `debt_and_interest`.",
        "3. Mortgage / home financing is classified as `housing` (purpose, not debt).",
        "4. `income` and `investments` may carry positive or negative values "
        "(deposit vs. withdrawal); the category does not change with sign.",
        "5. `other` is a last resort. If you have any reasonable hypothesis, "
        "prefer the closest specific category.",
        "",
        "Confidence:",
        "- `high` — the description is unambiguous (e.g., 'NETFLIX' → subscriptions).",
        "- `medium` — likely category but some ambiguity (e.g., 'PADARIA' could be food or other).",
        "- `low` — genuinely ambiguous; prefer flagging via low confidence rather than guessing.",
        "",
        "Return only the JSON object matching the schema.",
    ]
    return "\n".join(lines)


def build_human_prompt(
    description_normalized: str,
    *,
    few_shot: list[FewShotExample] | None,
) -> str:
    lines: list[str] = []
    if few_shot:
        lines.append("Examples (real corrections from this user — follow these closely):")
        for ex in few_shot:
            lines.append(f'"{ex.description}" → {ex.category.value}')
        lines.append("")
    lines.append(f"Classify the following: {description_normalized}")
    return "\n".join(lines)
