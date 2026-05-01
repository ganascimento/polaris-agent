from dataclasses import dataclass, field
from decimal import Decimal


@dataclass(frozen=True)
class MonthSummary:
    reference_month: str
    total_outflows: Decimal
    by_category: dict[str, Decimal] = field(default_factory=dict)


@dataclass(frozen=True)
class DeltaInfo:
    total_delta: Decimal
    total_delta_pct: Decimal


@dataclass(frozen=True)
class CompareReport:
    months: dict[str, MonthSummary]
    deltas: dict[str, DeltaInfo]


def compare_months(*, summaries: list[MonthSummary]) -> CompareReport:
    months_dict = {s.reference_month: s for s in summaries}
    deltas: dict[str, DeltaInfo] = {}
    for i in range(len(summaries) - 1):
        recent = summaries[i]
        prev = summaries[i + 1]
        delta = recent.total_outflows - prev.total_outflows
        if prev.total_outflows == 0:
            pct = Decimal("0")
        else:
            pct = (delta / prev.total_outflows * Decimal("100")).quantize(Decimal("0.01"))
        deltas[f"{recent.reference_month}_vs_{prev.reference_month}"] = DeltaInfo(
            total_delta=delta, total_delta_pct=pct
        )
    return CompareReport(months=months_dict, deltas=deltas)
