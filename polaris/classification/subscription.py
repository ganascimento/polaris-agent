from dataclasses import dataclass
from typing import Literal

from langchain_core.messages import HumanMessage, SystemMessage
from loguru import logger
from pydantic import BaseModel, ConfigDict
from sqlalchemy.orm import Session

from polaris.classification._normalization import normalize_description
from polaris.db.enums import SubscriptionSubcategory
from polaris.llm import StructuredOutputError, get_llm, structured_output, with_today


class _LLMSubscriptionOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    is_subscription: bool
    subcategory: SubscriptionSubcategory | None = None
    confidence: Literal["low", "medium", "high"] = "medium"


@dataclass(frozen=True)
class SubscriptionResult:
    is_subscription: bool
    subcategory: SubscriptionSubcategory | None
    confidence: Literal["low", "medium", "high"]
    description_normalized: str
    source: Literal["llm", "fallback"]


def build_subscription_system_prompt() -> str:
    lines = [
        "You determine whether a transaction description is a subscription "
        "and, if so, which subcategory it belongs to.",
        "",
        "Subcategories:",
        "- streaming: Netflix, Spotify, Disney+, HBO, video/music streaming services",
        "- gym: physical or online gym memberships, fitness apps with recurring billing",
        "- saas: SaaS tools (GitHub, Notion, Figma, ChatGPT, productivity software)",
        "- news: newspapers, magazines, news/journalism subscriptions",
        "- app_subscription: mobile app subscriptions not covered by the above "
        "(meditation apps, language apps, niche utilities)",
        "- other: legitimate subscription that does not fit any of the 5 specific buckets "
        "(hobby club, donation that recurs, etc.)",
        "",
        "Rules:",
        "1. If the description is NOT a subscription "
        "(e.g., a one-time grocery purchase miscategorized), set "
        "is_subscription=false and subcategory=null.",
        "2. If you are confident it is a subscription but cannot place it in one of "
        "the 5 specific buckets, use `other`.",
        "3. Confidence: high (unambiguous, e.g., 'NETFLIX'), medium (likely), low (uncertain).",
        "",
        "Return only the JSON object matching the schema.",
    ]
    return "\n".join(lines)


def build_subscription_human_prompt(description_normalized: str) -> str:
    return f"Classify the following: {description_normalized}"


class SubscriptionSubcategorizer:
    def __init__(self, session: Session) -> None:
        self.session = session

    def classify_subscription(self, description: str) -> SubscriptionResult:
        normalized = normalize_description(description)
        if not normalized:
            logger.info(
                "subscription_subcategorizer: empty description; defaulting to "
                "is_subscription=False"
            )
            return SubscriptionResult(
                is_subscription=False,
                subcategory=None,
                confidence="low",
                description_normalized="",
                source="fallback",
            )

        system = with_today(build_subscription_system_prompt())
        human = build_subscription_human_prompt(normalized)
        messages = [SystemMessage(content=system), HumanMessage(content=human)]

        chat = get_llm("subscription_subcategorizer", session=self.session)
        try:
            output = structured_output(chat, _LLMSubscriptionOutput, messages, max_retries=2)
        except StructuredOutputError as exc:
            logger.warning(
                "subscription_subcategorizer: schema validation failed for {!r}; "
                "falling back to is_subscription=False ({})",
                normalized,
                exc,
            )
            return SubscriptionResult(
                is_subscription=False,
                subcategory=None,
                confidence="low",
                description_normalized=normalized,
                source="fallback",
            )

        # Cross-field consistency: LLM occasionally returns inconsistent states.
        is_sub = output.is_subscription
        subcat = output.subcategory
        if not is_sub:
            subcat = None
        elif subcat is None:
            subcat = SubscriptionSubcategory.other

        logger.info(
            "subscription_subcategorizer: {!r} → is_sub={} subcategory={} "
            "(confidence={}, source=llm)",
            normalized,
            is_sub,
            subcat.value if subcat else None,
            output.confidence,
        )
        return SubscriptionResult(
            is_subscription=is_sub,
            subcategory=subcat,
            confidence=output.confidence,
            description_normalized=normalized,
            source="llm",
        )


def _fallback_result() -> SubscriptionResult:
    return SubscriptionResult(
        is_subscription=False,
        subcategory=None,
        confidence="low",
        description_normalized="",
        source="fallback",
    )


def apply_subscription_subcategory_to_template(
    session: Session,
    *,
    template_id: str,
    description: str | None = None,
) -> SubscriptionResult:
    # Lazy imports avoid a cycle: cards/expenses repos pull in domain entities
    # whose own __post_init__ touches polaris.classification.taxonomy.
    from polaris.expenses.repository import FixedExpenseTemplateRepository

    template_repo = FixedExpenseTemplateRepository(session)
    template = template_repo.find_by_id(template_id)
    if template is None:
        logger.warning(
            "subscription_subcategorizer: template {} not found; skipping",
            template_id,
        )
        return _fallback_result()

    if template.category != "subscriptions":
        logger.warning(
            "subscription_subcategorizer: template {} has category={!r} "
            "(not subscriptions); skipping",
            template_id,
            template.category,
        )
        return _fallback_result()

    desc = description if description is not None else template.description
    result = SubscriptionSubcategorizer(session).classify_subscription(desc)
    if result.is_subscription and result.subcategory is not None:
        template_repo.set_subscription_subcategory(template_id, result.subcategory)
    return result


def apply_subscription_subcategory_to_purchase(
    session: Session,
    *,
    purchase_id: str,
    description: str | None = None,
) -> SubscriptionResult:
    from polaris.cards.repository import CreditCardPurchaseRepository

    purchase_repo = CreditCardPurchaseRepository(session)
    purchase = purchase_repo.find_by_id(purchase_id)
    if purchase is None:
        logger.warning(
            "subscription_subcategorizer: purchase {} not found; skipping",
            purchase_id,
        )
        return _fallback_result()

    if purchase.category != "subscriptions":
        logger.warning(
            "subscription_subcategorizer: purchase {} has category={!r} "
            "(not subscriptions); skipping",
            purchase_id,
            purchase.category,
        )
        return _fallback_result()

    desc = description if description is not None else purchase.description
    result = SubscriptionSubcategorizer(session).classify_subscription(desc)
    if result.is_subscription and result.subcategory is not None:
        purchase_repo.set_subscription_subcategory(purchase_id, result.subcategory)
    return result
