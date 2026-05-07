from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from polaris.expenses.domain.fixed_expense_template import FixedExpenseTemplate
from polaris.expenses.repository import (
    FixedExpenseEntryRepository,
    FixedExpenseTemplateRepository,
)
from polaris.expenses.service import ExpensesService
from polaris.infra.db.enums import ExpenseKind
from polaris.infra.db.models.fixed_expense_entry import FixedExpenseEntryModel


def _seed_template(
    session: Session,
    *,
    description: str,
    due_day: int = 10,
    default_value: Decimal = Decimal("100"),
    active: bool = True,
    kind: ExpenseKind = ExpenseKind.recurring,
    commitment_id: str | None = None,
) -> str:
    repo = FixedExpenseTemplateRepository(session)
    saved = repo.upsert(
        FixedExpenseTemplate(
            id=None,
            description=description,
            category="other",
            due_day=due_day,
            default_value=default_value,
            kind=kind,
            subscription_subcategory=None,
            commitment_id=commitment_id,
            active=active,
            created_at=None,
            disabled_at=None,
            ingestion_id=None,
        )
    )
    if not active:
        # The dataclass disallows setting `disabled_at` without `active=False`,
        # but the upsert path went through with `active=True` first via
        # __post_init__. Re-flag in DB.
        from polaris.infra.db.models.fixed_expense_template import (
            FixedExpenseTemplateModel,
        )

        row = session.get(FixedExpenseTemplateModel, saved.id)
        row.active = False
        session.flush()
    return saved.id


def test_creates_entries_for_each_active_template(integration_db_session: Session):
    for d in ("Aluguel", "Internet", "Academia"):
        _seed_template(integration_db_session, description=d)

    service = ExpensesService(integration_db_session)
    result = service.materialize_month("2026-04")
    assert len(result.created) == 3
    assert result.skipped_existing == 0
    assert all(e.paid is False for e in result.created)


def test_idempotent_re_run_does_not_duplicate(integration_db_session: Session):
    _seed_template(integration_db_session, description="Aluguel")
    service = ExpensesService(integration_db_session)
    service.materialize_month("2026-04")
    second = service.materialize_month("2026-04")
    assert len(second.created) == 0
    assert second.skipped_existing == 1
    count = integration_db_session.scalar(select(func.count()).select_from(FixedExpenseEntryModel))
    assert count == 1


def test_skips_income_category_templates(integration_db_session: Session):
    """Income belongs in user_income_history, never in fixed_expense_entry.
    Even if a template with category=income reaches the DB (legacy / bypass),
    materialisation must skip it to avoid recreating an outflow row monthly."""
    _seed_template(integration_db_session, description="Aluguel")
    repo = FixedExpenseTemplateRepository(integration_db_session)
    saved = repo.upsert(
        FixedExpenseTemplate(
            id=None,
            description="Salário",
            category="income",
            due_day=5,
            default_value=Decimal("30000"),
            kind=ExpenseKind.recurring,
            subscription_subcategory=None,
            commitment_id=None,
            active=True,
            created_at=None,
            disabled_at=None,
            ingestion_id=None,
        )
    )
    assert saved.id is not None

    service = ExpensesService(integration_db_session)
    result = service.materialize_month("2026-04")

    descriptions = {e.description for e in result.created}
    assert "Salário" not in descriptions
    assert "Aluguel" in descriptions
    assert result.skipped_income == 1


def test_skips_inactive_templates(integration_db_session: Session):
    _seed_template(integration_db_session, description="Aluguel", active=True)
    _seed_template(integration_db_session, description="Internet", active=True)
    _seed_template(integration_db_session, description="Old gym", active=False)

    service = ExpensesService(integration_db_session)
    result = service.materialize_month("2026-04")
    assert len(result.created) == 2
    assert result.skipped_inactive == 1
    descriptions = {e.description for e in result.created}
    assert "Old gym" not in descriptions


def test_due_date_calculated_per_month(integration_db_session: Session):
    _seed_template(integration_db_session, description="Aluguel", due_day=15)
    service = ExpensesService(integration_db_session)
    result = service.materialize_month("2026-04")
    assert result.created[0].due_date == date(2026, 4, 15)


def test_due_date_clamped_for_february(integration_db_session: Session):
    _seed_template(integration_db_session, description="Aluguel", due_day=31)
    service = ExpensesService(integration_db_session)
    result = service.materialize_month("2026-02")
    assert result.created[0].due_date == date(2026, 2, 28)


def test_denormalises_description_and_category(integration_db_session: Session):
    template_id = _seed_template(integration_db_session, description="Aluguel original")
    service = ExpensesService(integration_db_session)
    service.materialize_month("2026-04")
    integration_db_session.flush()

    # Mutate the template in place; old entries must keep the old description.
    template_repo = FixedExpenseTemplateRepository(integration_db_session)
    tpl = template_repo.find_by_description("Aluguel original")
    tpl.description = "Aluguel renomeado"
    template_repo.save(tpl)
    integration_db_session.flush()

    # Materialise a different month; entry for that month uses the new
    # description, but the previously persisted entry stays unchanged.
    service.materialize_month("2026-05")
    rows = integration_db_session.scalars(
        select(FixedExpenseEntryModel).where(FixedExpenseEntryModel.template_id == template_id)
    ).all()
    descriptions = {(r.reference_month, r.description) for r in rows}
    assert descriptions == {
        ("2026-04", "Aluguel original"),
        ("2026-05", "Aluguel renomeado"),
    }


def test_preserves_paid_status_on_re_run(integration_db_session: Session):
    _seed_template(integration_db_session, description="Aluguel")
    service = ExpensesService(integration_db_session)
    result = service.materialize_month("2026-04")
    entry_id = result.created[0].id

    # Mark the entry as paid.
    repo = FixedExpenseEntryRepository(integration_db_session)
    entry = repo.find_by_id(entry_id)
    entry.mark_paid(datetime.now(UTC))
    repo.save(entry)
    integration_db_session.flush()

    # Re-run materialise — the existing entry must keep `paid=True`.
    service.materialize_month("2026-04")
    refreshed = repo.find_by_id(entry_id)
    assert refreshed.paid is True


def test_does_not_commit(integration_db_session: Session):
    _seed_template(integration_db_session, description="Aluguel")
    service = ExpensesService(integration_db_session)
    service.materialize_month("2026-04")
    integration_db_session.rollback()
    count = integration_db_session.scalar(select(func.count()).select_from(FixedExpenseEntryModel))
    assert count == 0


def test_caller_commit_persists(integration_db_session: Session):
    _seed_template(integration_db_session, description="Aluguel")
    service = ExpensesService(integration_db_session)
    service.materialize_month("2026-04")
    integration_db_session.commit()
    count = integration_db_session.scalar(select(func.count()).select_from(FixedExpenseEntryModel))
    assert count == 1


def test_long_term_active_creates_entry(integration_db_session: Session):
    from uuid import uuid4

    from polaris.infra.db.models.long_term_commitment import LongTermCommitmentModel

    cid = str(uuid4())
    integration_db_session.add(
        LongTermCommitmentModel(
            id=cid,
            description="Apto",
            category="financing",
            start_date=date(2026, 1, 1),
            end_date=date(2030, 1, 1),
            total_installments=48,
            monthly_value=Decimal("1500"),
        )
    )
    integration_db_session.flush()

    _seed_template(
        integration_db_session,
        description="Financiamento",
        kind=ExpenseKind.long_term,
        commitment_id=cid,
        active=True,
    )
    service = ExpensesService(integration_db_session)
    result = service.materialize_month("2026-04")
    assert len(result.created) == 1


@pytest.mark.usefixtures("cli_db")
def test_run_monthly_materialization_creates_session_and_commits():
    from polaris.entrypoints.scheduler.jobs.monthly_materialization import (
        run_monthly_materialization,
    )
    from polaris.infra.db import engine as _engine_module

    with _engine_module.get_session() as session:
        _seed_template(session, description="Aluguel")
        session.commit()

    run_monthly_materialization(today=date(2026, 4, 1))

    with _engine_module.get_session() as session:
        count = session.scalar(select(func.count()).select_from(FixedExpenseEntryModel))
        assert count == 1


@pytest.mark.usefixtures("cli_db")
def test_run_monthly_materialization_rolls_back_on_exception(monkeypatch):
    from polaris.entrypoints.scheduler.jobs.monthly_materialization import (
        run_monthly_materialization,
    )
    from polaris.infra.db import engine as _engine_module

    with _engine_module.get_session() as session:
        _seed_template(session, description="Aluguel")
        session.commit()

    def boom(self, reference_month, *, now=None):
        raise RuntimeError("simulated failure")

    monkeypatch.setattr("polaris.expenses.service.ExpensesService.materialize_month", boom)

    with pytest.raises(RuntimeError, match="simulated failure"):
        run_monthly_materialization(today=date(2026, 4, 1))

    with _engine_module.get_session() as session:
        count = session.scalar(select(func.count()).select_from(FixedExpenseEntryModel))
        assert count == 0
