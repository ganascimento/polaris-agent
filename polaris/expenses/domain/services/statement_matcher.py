"""Pure planner: dedup parsed transactions and match outflows against open entries.

Mirrors the approach in `delta_sync_planner` (feature 22) and `invoice_matcher`
(feature 23): the function is pure, accepts already-loaded inputs, and returns
one decision per parsed transaction. Persistence and DB I/O happen in the
service layer.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Literal, Protocol

from polaris.expenses.domain.bank_transaction import BankTransaction
from polaris.expenses.domain.fixed_expense_entry import FixedExpenseEntry


@dataclass
class MatcherParsedTransaction:
    """Narrowed view of `polaris.ingestion.parsers.statement.ParsedTransaction`.

    The mirror keeps the domain free of Pydantic / ingestion imports.
    """

    occurred_at: datetime
    value: Decimal
    description: str
    raw_description: str
    external_id: str | None
    pending: bool


class Embedder(Protocol):
    def embed(self, texts: list[str]) -> list[list[float]]: ...


@dataclass
class StatementMatchDecision:
    action: Literal[
        "new_transaction", "update_pending", "duplicate", "ambiguous_match"
    ]
    parsed_tx: MatcherParsedTransaction
    existing_tx: BankTransaction | None = None
    entry_match: FixedExpenseEntry | None = None
    entry_candidates: list[FixedExpenseEntry] = field(default_factory=list)
    similarity_score: float | None = None


def _cosine_similarity(a: list[float], b: list[float]) -> float:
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


def _normalise(dt: datetime) -> datetime:
    """Treat naive datetimes as UTC. SQLite drops tzinfo on roundtrip even
    though the column is `DateTime(timezone=True)`; comparing a naive existing
    against a tz-aware parsed would silently fail dedup."""
    if dt.tzinfo is None:
        from datetime import timezone

        return dt.replace(tzinfo=timezone.utc)
    return dt


def _is_duplicate_of(parsed: MatcherParsedTransaction, existing: BankTransaction) -> bool:
    return (
        _normalise(existing.occurred_at) == _normalise(parsed.occurred_at)
        and existing.value == parsed.value
        and existing.description.lower() == parsed.description.lower()
    )


def plan_statement(
    *,
    parsed: list[MatcherParsedTransaction],
    existing_transactions: list[BankTransaction],
    open_entries: list[FixedExpenseEntry],
    embedder: Embedder,
    day_window: int = 5,
    sim_threshold: float = 0.70,
    ambiguous_threshold: float = 0.55,
) -> list[StatementMatchDecision]:
    """Decide per parsed transaction: dedup vs. new vs. update vs. ambiguous.

    Match-to-entry happens only for `new_transaction` / `update_pending` when
    the transaction is an outflow (`value < 0`). Each entry can match at most
    one transaction in a single run.
    """
    by_external = {
        tx.external_id: tx
        for tx in existing_transactions
        if tx.external_id is not None
    }
    matched_entry_ids: set[str] = set()
    decisions: list[StatementMatchDecision] = []

    for tx in parsed:
        existing: BankTransaction | None = None
        action: Literal["new_transaction", "update_pending", "duplicate"]
        if tx.external_id is not None and tx.external_id in by_external:
            existing = by_external[tx.external_id]
            if _is_duplicate_of(tx, existing):
                decisions.append(
                    StatementMatchDecision(
                        action="duplicate", parsed_tx=tx, existing_tx=existing
                    )
                )
                continue
            action = "update_pending"
        else:
            existing = next(
                (
                    e
                    for e in existing_transactions
                    if tx.external_id is None
                    and e.external_id is None
                    and _is_duplicate_of(tx, e)
                ),
                None,
            )
            if existing is not None:
                decisions.append(
                    StatementMatchDecision(
                        action="duplicate", parsed_tx=tx, existing_tx=existing
                    )
                )
                continue
            action = "new_transaction"

        # Match-to-entry only for outflows
        entry_match: FixedExpenseEntry | None = None
        entry_candidates: list[FixedExpenseEntry] = []
        similarity_score: float | None = None
        if tx.value < 0:
            window = timedelta(days=day_window)
            abs_value = abs(tx.value)
            tx_date = tx.occurred_at.date()
            pool = [
                e
                for e in open_entries
                if e.id not in matched_entry_ids
                and e.value == abs_value
                and abs((e.due_date - tx_date).days) <= window.days
            ]
            if len(pool) == 1:
                entry_match = pool[0]
            elif len(pool) > 1:
                texts = [tx.description] + [e.description for e in pool]
                vecs = embedder.embed(texts)
                sims = sorted(
                    (
                        (_cosine_similarity(vecs[0], v), e)
                        for v, e in zip(vecs[1:], pool)
                    ),
                    key=lambda p: p[0],
                    reverse=True,
                )
                top_sim, top_e = sims[0]
                second_sim = sims[1][0] if len(sims) > 1 else 0.0
                similarity_score = top_sim
                if top_sim >= sim_threshold and (top_sim - second_sim) >= 0.05:
                    entry_match = top_e
                elif top_sim >= ambiguous_threshold:
                    entry_candidates = [e for s, e in sims if s >= ambiguous_threshold]

        if entry_match is not None:
            assert entry_match.id is not None
            matched_entry_ids.add(entry_match.id)

        if entry_candidates:
            decisions.append(
                StatementMatchDecision(
                    action="ambiguous_match",
                    parsed_tx=tx,
                    existing_tx=existing,
                    entry_candidates=entry_candidates,
                    similarity_score=similarity_score,
                )
            )
            # Re-tag underlying action so the service still creates/updates the tx
            decisions[-1].action = "ambiguous_match"
            # Remember whether the underlying state was new or update via existing_tx
            continue

        decisions.append(
            StatementMatchDecision(
                action=action,
                parsed_tx=tx,
                existing_tx=existing,
                entry_match=entry_match,
                similarity_score=similarity_score,
            )
        )

    return decisions
