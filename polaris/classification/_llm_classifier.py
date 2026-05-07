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
        "Classify one transaction description into exactly one category.",
        "",
        "Categories:",
    ]
    for cat, desc in category_descriptions().items():
        lines.append(f"- {cat.value}: {desc}")
    lines += [
        "",
        "Rules:",
        "1. Taxonomy is flat; no subcategories.",
        "2. `debt_and_interest` = interest, late fees, bank charges. "
        "Installment purchases use the purchase category.",
        "3. Mortgage/home financing = `housing`.",
        "4. `income` and `investments` can be positive or negative; sign does not change category.",
        "5. `other` is a last resort; prefer the closest specific category.",
        "",
        "Confidence:",
        "- `high`: unambiguous, e.g. NETFLIX -> subscriptions.",
        "- `medium`: likely, with ambiguity, e.g. PADARIA.",
        "- `low`: genuinely ambiguous; flag low rather than overclaim.",
        "",
        "Return only schema-valid JSON.",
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
