from dataclasses import dataclass, field
from decimal import Decimal
from typing import Literal, Protocol

from polaris.expenses.domain.fixed_expense_template import FixedExpenseTemplate


@dataclass
class ParsedFixedExpenseRow:
    """Mirror of polaris.ingestion.parsers.spreadsheet.ParsedFixedExpenseRow,
    narrowed to the fields the planner needs. The mirror exists so the domain
    layer never depends on ingestion (pydantic) — adapters convert at the
    boundary inside ExpensesService.
    """

    description: str
    due_day: int
    value: Decimal
    raw_row: dict[str, str] = field(default_factory=dict)


class Embedder(Protocol):
    def embed(self, texts: list[str]) -> list[list[float]]: ...


@dataclass
class DeltaDecision:
    action: Literal["create", "update_value", "disable", "noop", "ambiguous"]
    parsed_row: ParsedFixedExpenseRow | None = None
    existing_template: FixedExpenseTemplate | None = None
    candidates: list[FixedExpenseTemplate] = field(default_factory=list)
    similarity_score: float | None = None


def _cosine_similarity(a: list[float], b: list[float]) -> float:
    # Local pure helper to keep domain free of _embeddings import; mirrors
    # polaris.expenses._embeddings.cosine_similarity exactly.
    if len(a) != len(b):
        raise ValueError(f"vector length mismatch: {len(a)} vs {len(b)}")
    dot = 0.0
    na = 0.0
    nb = 0.0
    for x, y in zip(a, b):
        dot += x * y
        na += x * x
        nb += y * y
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / ((na**0.5) * (nb**0.5))


def plan_delta(
    *,
    parsed_rows: list[ParsedFixedExpenseRow],
    existing_templates: list[FixedExpenseTemplate],
    embedder: Embedder,
    fuzzy_threshold: float = 0.85,
    ambiguous_threshold: float = 0.70,
    margin: float = 0.05,
) -> list[DeltaDecision]:
    """Decide create/update/disable/noop/ambiguous per parsed row.

    Pure function: same inputs always produce the same decisions. Returns one
    decision per parsed row plus one decision per existing template not
    referenced by any match (disable if active, noop if already inactive).
    """
    by_lower = {t.description.lower(): t for t in existing_templates}
    matched_template_ids: set[int] = set()
    decisions: list[DeltaDecision] = []
    remaining_rows: list[ParsedFixedExpenseRow] = []

    # 1) exact match by lower(description)
    for row in parsed_rows:
        existing = by_lower.get(row.description.lower())
        if existing is None:
            remaining_rows.append(row)
            continue
        matched_template_ids.add(id(existing))
        if not existing.active:
            decisions.append(
                DeltaDecision(action="noop", parsed_row=row, existing_template=existing)
            )
            continue
        if existing.default_value == row.value:
            decisions.append(
                DeltaDecision(action="noop", parsed_row=row, existing_template=existing)
            )
        else:
            decisions.append(
                DeltaDecision(
                    action="update_value", parsed_row=row, existing_template=existing
                )
            )

    # 2) fuzzy match via embeddings (single batch call)
    if remaining_rows and existing_templates:
        texts = [r.description for r in remaining_rows] + [
            t.description for t in existing_templates
        ]
        vecs = embedder.embed(texts)
        row_vecs = vecs[: len(remaining_rows)]
        tpl_vecs = vecs[len(remaining_rows) :]
        for row, rvec in zip(remaining_rows, row_vecs):
            sims = sorted(
                (
                    (_cosine_similarity(rvec, tvec), t)
                    for tvec, t in zip(tpl_vecs, existing_templates)
                ),
                key=lambda p: p[0],
                reverse=True,
            )
            if not sims:
                decisions.append(DeltaDecision(action="create", parsed_row=row))
                continue
            top_sim, top_t = sims[0]
            second_sim = sims[1][0] if len(sims) > 1 else 0.0
            if top_sim >= fuzzy_threshold and (top_sim - second_sim) >= margin:
                matched_template_ids.add(id(top_t))
                if top_t.active and top_t.default_value == row.value:
                    decisions.append(
                        DeltaDecision(
                            action="noop",
                            parsed_row=row,
                            existing_template=top_t,
                            similarity_score=top_sim,
                        )
                    )
                elif not top_t.active:
                    decisions.append(
                        DeltaDecision(
                            action="noop",
                            parsed_row=row,
                            existing_template=top_t,
                            similarity_score=top_sim,
                        )
                    )
                else:
                    decisions.append(
                        DeltaDecision(
                            action="update_value",
                            parsed_row=row,
                            existing_template=top_t,
                            similarity_score=top_sim,
                        )
                    )
            elif top_sim >= ambiguous_threshold:
                candidates = [t for sim, t in sims if sim >= ambiguous_threshold]
                decisions.append(
                    DeltaDecision(
                        action="ambiguous",
                        parsed_row=row,
                        candidates=candidates,
                        similarity_score=top_sim,
                    )
                )
            else:
                decisions.append(DeltaDecision(action="create", parsed_row=row))
    else:
        for row in remaining_rows:
            decisions.append(DeltaDecision(action="create", parsed_row=row))

    # 3) templates not referenced → disable (or noop if already inactive)
    for t in existing_templates:
        if id(t) in matched_template_ids:
            continue
        if t.active:
            decisions.append(DeltaDecision(action="disable", existing_template=t))
        else:
            decisions.append(DeltaDecision(action="noop", existing_template=t))

    return decisions
