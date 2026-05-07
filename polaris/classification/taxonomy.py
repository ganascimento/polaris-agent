from polaris.infra.db.enums import TransactionCategory

TAXONOMY_VERSION: int = 1


def is_valid_category(value: str) -> bool:
    if not isinstance(value, str) or not value:
        return False
    return value in {m.value for m in TransactionCategory}


def coerce_category(
    value: str | None,
    *,
    default: TransactionCategory = TransactionCategory.other,
) -> TransactionCategory:
    if value is None or value == "":
        return default
    try:
        return TransactionCategory(value)
    except ValueError:
        valid = sorted(m.value for m in TransactionCategory)
        raise ValueError(f"unknown category: {value!r} (valid: {valid})") from None


def category_descriptions() -> dict[TransactionCategory, str]:
    return {
        TransactionCategory.housing: (
            "rent, mortgage, condo fees, utilities (power/water/gas/internet)"
        ),
        TransactionCategory.food: "groceries, restaurants, delivery, bakery",
        TransactionCategory.transport: (
            "fuel, ride-hailing, public transit, vehicle maintenance, vehicle taxes"
        ),
        TransactionCategory.health: ("health insurance, pharmacy, medical appointments, exams"),
        TransactionCategory.education: ("schools, universities, courses, books, certifications"),
        TransactionCategory.leisure_and_personal: (
            "travel, bars, cinema, events, clothing, beauty, hobbies"
        ),
        TransactionCategory.subscriptions: (
            "streaming, gym, SaaS, news subscriptions, app subscriptions"
        ),
        TransactionCategory.debt_and_interest: (
            "interest on revolving credit, late fees, bank charges"
        ),
        TransactionCategory.income: "salary, freelance income, refunds, reimbursements",
        TransactionCategory.investments: (
            "deposits to investments, withdrawals, yields, financial applications"
        ),
        TransactionCategory.other: ("fallback when nothing else fits clearly (should be rare)"),
    }
