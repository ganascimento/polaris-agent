from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Literal

InsightType = Literal[
    "category_above_average",
    "end_of_month_concentration",
    "sustained_increase",
]


CATEGORY_OVERAGE_THRESHOLD = Decimal("1.30")
END_OF_MONTH_THRESHOLD = Decimal("0.60")


@dataclass(frozen=True)
class Insight:
    type: InsightType
    category: str | None = None
    current: Decimal | None = None
    mean_3m: Decimal | None = None
    delta_pct: Decimal | None = None
    extra: dict[str, Any] = field(default_factory=dict)


def detect_patterns(
    *,
    current_month: str,
    current_spend_by_category: dict[str, Decimal],
    prev3_spend_by_category: dict[str, list[Decimal]],
    current_spend_after_day20: Decimal,
    current_total_outflows: Decimal,
) -> list[Insight]:
    _ = current_month  # reserved for symmetry
    insights: list[Insight] = []

    # Category above average
    above: list[Insight] = []
    for cat, current in current_spend_by_category.items():
        prev_list = prev3_spend_by_category.get(cat, [])
        if len(prev_list) < 3:
            continue
        mean = sum(prev_list, Decimal("0")) / Decimal(len(prev_list))
        if mean == 0:
            continue
        ratio = current / mean
        if ratio > CATEGORY_OVERAGE_THRESHOLD:
            above.append(
                Insight(
                    type="category_above_average",
                    category=cat,
                    current=current,
                    mean_3m=mean.quantize(Decimal("0.01")),
                    delta_pct=((ratio - 1) * Decimal("100")).quantize(Decimal("0.01")),
                )
            )
    above.sort(key=lambda i: i.delta_pct or Decimal("0"), reverse=True)
    insights.extend(above)

    # End of month concentration
    if current_total_outflows > 0:
        ratio = current_spend_after_day20 / current_total_outflows
        if ratio > END_OF_MONTH_THRESHOLD:
            insights.append(
                Insight(
                    type="end_of_month_concentration",
                    extra={
                        "after_day_20": str(current_spend_after_day20),
                        "total": str(current_total_outflows),
                        "ratio": str(ratio.quantize(Decimal("0.0001"))),
                    },
                )
            )

    # Sustained increase: take last 3 of [prev3..., current] and check strictly increasing
    sustained: list[Insight] = []
    all_categories = set(prev3_spend_by_category.keys()) | set(current_spend_by_category.keys())
    for cat in all_categories:
        history = list(prev3_spend_by_category.get(cat, []))
        full = history + [current_spend_by_category.get(cat, Decimal("0"))]
        if len(full) < 3:
            continue
        tail = full[-3:]
        if tail[0] < tail[1] < tail[2]:
            sustained.append(
                Insight(
                    type="sustained_increase",
                    category=cat,
                    extra={"values": [str(v) for v in tail]},
                )
            )
    insights.extend(sustained)

    return insights
