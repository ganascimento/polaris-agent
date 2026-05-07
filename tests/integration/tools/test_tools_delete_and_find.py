"""Integration tests for the two new tools introduced after the
"removed entry was actually marked paid" + "no cross-month search" bugs:

- delete_one_shot_expense: hard-delete one-shot entries (template_id=null).
- find_entries_by_description: cross-month search by description.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from polaris.db.enums import ExpenseKind
from polaris.db.models.fixed_expense_entry import FixedExpenseEntryModel
from polaris.db.models.fixed_expense_template import FixedExpenseTemplateModel
from polaris.tools._schemas.expenses import (
    DeleteOneShotExpenseInput,
    FindEntriesByDescriptionInput,
)
from polaris.tools.envelope import ResultCode
from polaris.tools.expenses import (
    _delete_one_shot_expense,
    _find_entries_by_description,
)


def _new_id() -> str:
    return str(uuid4())


def _seed_template(session: Session, *, description: str) -> FixedExpenseTemplateModel:
    m = FixedExpenseTemplateModel(
        id=_new_id(),
        description=description,
        category="other",
        default_value=Decimal("100"),
        due_day=10,
        kind=ExpenseKind.recurring,
        active=True,
    )
    session.add(m)
    session.flush()
    return m


def _seed_entry(
    session: Session,
    *,
    description: str,
    reference_month: str,
    value: Decimal = Decimal("100"),
    template: FixedExpenseTemplateModel | None = None,
    paid: bool = False,
) -> FixedExpenseEntryModel:
    year, month = (int(p) for p in reference_month.split("-"))
    m = FixedExpenseEntryModel(
        id=_new_id(),
        template_id=template.id if template else None,
        reference_month=reference_month,
        description=description,
        category="other",
        value=value,
        due_date=date(year, month, 28),
        paid=paid,
    )
    session.add(m)
    session.flush()
    return m


# ---------------------------------------------------------------------------
# delete_one_shot_expense
# ---------------------------------------------------------------------------


def test_delete_one_shot_removes_entry_when_template_id_is_null(cli_db):
    engine, _ = cli_db
    with Session(engine) as session:
        e = _seed_entry(
            session,
            description="Pagamento Serviço Ronaldo",
            reference_month="2025-12",
            value=Decimal("3000"),
        )
        eid = e.id
        session.commit()

    args = DeleteOneShotExpenseInput.model_construct(entry_id=eid)
    result = _delete_one_shot_expense(args)
    assert result.ok
    assert result.data["id"] == eid

    with Session(engine) as session:
        rows = session.execute(select(FixedExpenseEntryModel)).scalars().all()
    assert rows == []


def test_delete_one_shot_finds_by_description_with_accent_fold(cli_db):
    engine, _ = cli_db
    with Session(engine) as session:
        _seed_entry(
            session,
            description="Pagamento Serviço Ronaldo",
            reference_month="2025-11",
            value=Decimal("3000"),
        )
        session.commit()

    # Whisper-style transcription drops accents — must still match.
    args = DeleteOneShotExpenseInput.model_construct(
        description="Servico Ronaldo", reference_month="2025-11"
    )
    result = _delete_one_shot_expense(args)
    assert result.ok

    with Session(engine) as session:
        rows = session.execute(select(FixedExpenseEntryModel)).scalars().all()
    assert rows == []


def test_delete_one_shot_refuses_template_backed_entry(cli_db):
    """Deleting an entry that originated from a template would let the next
    monthly cron tick silently recreate it. The user is forced toward
    disable_expense_template instead."""
    engine, _ = cli_db
    with Session(engine) as session:
        tpl = _seed_template(session, description="Aluguel")
        e = _seed_entry(
            session, description="Aluguel", reference_month="2026-05", template=tpl
        )
        eid = e.id
        session.commit()

    args = DeleteOneShotExpenseInput.model_construct(entry_id=eid)
    result = _delete_one_shot_expense(args)
    assert not result.ok
    assert result.error is not None
    assert result.error.code == ResultCode.invalid_args
    assert "disable_expense_template" in (result.error.retry_hint or "")

    with Session(engine) as session:
        rows = session.execute(select(FixedExpenseEntryModel)).scalars().all()
    assert len(rows) == 1


def test_delete_one_shot_returns_not_found_for_unknown_entry(cli_db):
    args = DeleteOneShotExpenseInput.model_construct(entry_id="nonexistent-id")
    result = _delete_one_shot_expense(args)
    assert not result.ok
    assert result.error is not None
    assert result.error.code == ResultCode.not_found


# ---------------------------------------------------------------------------
# find_entries_by_description
# ---------------------------------------------------------------------------


def test_find_entries_returns_matches_across_months(cli_db, monkeypatch):
    """Search must span multiple months — the original bug was list_expenses
    only covering a single reference_month, leading the LLM to answer "no
    records found" when entries existed in other months."""
    engine, _ = cli_db
    with Session(engine) as session:
        _seed_entry(
            session,
            description="Pagamento Serviço Ronaldo",
            reference_month="2025-11",
            value=Decimal("3000"),
        )
        _seed_entry(
            session,
            description="Pagamento Serviço Ronaldo",
            reference_month="2025-12",
            value=Decimal("3000"),
        )
        _seed_entry(
            session,
            description="Pagamento Serviço Ronaldo",
            reference_month="2026-05",
            value=Decimal("4000"),
        )
        # Decoy that should NOT match.
        _seed_entry(
            session, description="Aluguel", reference_month="2025-12", value=Decimal("2500")
        )
        session.commit()

    monkeypatch.setattr(
        "polaris.tools.expenses._now",
        lambda: datetime(2026, 5, 15, tzinfo=UTC),
    )
    args = FindEntriesByDescriptionInput(description="Ronaldo", months_back=12)
    result = _find_entries_by_description(args)
    assert result.ok
    assert result.data["total_count"] == 3
    months = sorted(e["reference_month"] for e in result.data["entries"])
    assert months == ["2025-11", "2025-12", "2026-05"]
    assert Decimal(result.data["totals"]["total_value"]) == Decimal("10000")


def test_find_entries_respects_months_back_window(cli_db, monkeypatch):
    engine, _ = cli_db
    with Session(engine) as session:
        _seed_entry(
            session,
            description="Pagamento Serviço Ronaldo",
            reference_month="2024-01",
            value=Decimal("3000"),
        )
        _seed_entry(
            session,
            description="Pagamento Serviço Ronaldo",
            reference_month="2026-05",
            value=Decimal("4000"),
        )
        session.commit()

    monkeypatch.setattr(
        "polaris.tools.expenses._now",
        lambda: datetime(2026, 5, 15, tzinfo=UTC),
    )
    # Only 6 months back from May 2026: cutoff = December 2025 → 2024-01 excluded.
    args = FindEntriesByDescriptionInput(description="Ronaldo", months_back=6)
    result = _find_entries_by_description(args)
    assert result.ok
    assert result.data["total_count"] == 1
    assert result.data["entries"][0]["reference_month"] == "2026-05"


def test_find_entries_accent_insensitive(cli_db, monkeypatch):
    engine, _ = cli_db
    with Session(engine) as session:
        _seed_entry(
            session,
            description="Condomínio extra",
            reference_month="2026-05",
            value=Decimal("400"),
        )
        session.commit()

    monkeypatch.setattr(
        "polaris.tools.expenses._now",
        lambda: datetime(2026, 5, 15, tzinfo=UTC),
    )
    args = FindEntriesByDescriptionInput(description="condominio")
    result = _find_entries_by_description(args)
    assert result.ok
    assert result.data["total_count"] == 1
