"""Pure matcher: decide create_purchase / match_purchase / ambiguous per parsed line.

Mirrors the planner pattern from `polaris/expenses/domain/services/delta_sync_planner.py`
— same fuzzy / ambiguous threshold semantics — but operates over `CreditCardPurchase`
filtered by `(card_id, installments_total, first_installment_month)`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Literal, Protocol

from polaris.cards.domain.credit_card_purchase import CreditCardPurchase


@dataclass
class MatcherParsedLine:
    """Narrowed view of `ParsedInvoiceLine` used by the matcher.

    The mirror exists so the domain layer never depends on `polaris.ingestion`
    (Pydantic). Adapters convert at the boundary inside `CardsService`.
    """

    description: str
    value: Decimal
    installment_current: int
    installments_total: int
    last_installment_month: str
    raw_description: str


class Embedder(Protocol):
    def embed(self, texts: list[str]) -> list[list[float]]: ...


@dataclass
class MatchDecision:
    action: Literal["create_purchase", "match_purchase", "ambiguous"]
    parsed_line: MatcherParsedLine
    first_installment_month: str
    existing_purchase: CreditCardPurchase | None = None
    candidates: list[CreditCardPurchase] = field(default_factory=list)
    similarity_score: float | None = None


def _shift_year_month(ym: str, months_offset: int) -> str:
    """Return YYYY-MM = ym - months_offset months."""
    y, m = map(int, ym.split("-"))
    total = y * 12 + (m - 1) - months_offset
    ny, nm = divmod(total, 12)
    return f"{ny:04d}-{nm + 1:02d}"


def _cosine_similarity(a: list[float], b: list[float]) -> float:
    if len(a) != len(b):
        raise ValueError(f"vector length mismatch: {len(a)} vs {len(b)}")
    dot = 0.0
    na = 0.0
    nb = 0.0
    for x, y in zip(a, b, strict=True):
        dot += x * y
        na += x * x
        nb += y * y
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / ((na**0.5) * (nb**0.5))


def match_invoice_lines(
    *,
    parsed_lines: list[MatcherParsedLine],
    reference_month: str,
    card_id: str,
    existing_purchases: list[CreditCardPurchase],
    embedder: Embedder,
    fuzzy_threshold: float = 0.85,
    ambiguous_threshold: float = 0.70,
    margin: float = 0.05,
) -> list[MatchDecision]:
    """Decide create/match/ambiguous per parsed line.

    Pure function: same inputs always produce the same decisions. Caller is
    responsible for filtering `existing_purchases` to the relevant card or
    passing them all (the matcher re-filters by `card_id`).
    """
    decisions: list[MatchDecision] = []
    for parsed in parsed_lines:
        first_im = _shift_year_month(reference_month, parsed.installment_current - 1)

        # 1) exact match by (card_id, lower(description), installments_total, first_im)
        exact = next(
            (
                p
                for p in existing_purchases
                if p.card_id == card_id
                and p.description.lower() == parsed.description.lower()
                and p.installments_total == parsed.installments_total
                and p.first_installment_month == first_im
            ),
            None,
        )
        if exact is not None:
            decisions.append(
                MatchDecision(
                    action="match_purchase",
                    parsed_line=parsed,
                    first_installment_month=first_im,
                    existing_purchase=exact,
                )
            )
            continue

        # 2) fuzzy match — restrict to (card_id, installments_total, first_im)
        candidates_pool = [
            p
            for p in existing_purchases
            if p.card_id == card_id
            and p.installments_total == parsed.installments_total
            and p.first_installment_month == first_im
        ]
        if not candidates_pool:
            decisions.append(
                MatchDecision(
                    action="create_purchase",
                    parsed_line=parsed,
                    first_installment_month=first_im,
                )
            )
            continue

        texts = [parsed.description] + [p.description for p in candidates_pool]
        vecs = embedder.embed(texts)
        parsed_vec = vecs[0]
        sims = sorted(
            (
                (_cosine_similarity(parsed_vec, v), p)
                for v, p in zip(vecs[1:], candidates_pool, strict=True)
            ),
            key=lambda pair: pair[0],
            reverse=True,
        )
        top_sim, top_p = sims[0]
        second_sim = sims[1][0] if len(sims) > 1 else 0.0
        if top_sim >= fuzzy_threshold and (top_sim - second_sim) >= margin:
            decisions.append(
                MatchDecision(
                    action="match_purchase",
                    parsed_line=parsed,
                    first_installment_month=first_im,
                    existing_purchase=top_p,
                    similarity_score=top_sim,
                )
            )
        elif top_sim >= ambiguous_threshold:
            cands = [p for s, p in sims if s >= ambiguous_threshold]
            decisions.append(
                MatchDecision(
                    action="ambiguous",
                    parsed_line=parsed,
                    first_installment_month=first_im,
                    candidates=cands,
                    similarity_score=top_sim,
                )
            )
        else:
            decisions.append(
                MatchDecision(
                    action="create_purchase",
                    parsed_line=parsed,
                    first_installment_month=first_im,
                )
            )

    return decisions
