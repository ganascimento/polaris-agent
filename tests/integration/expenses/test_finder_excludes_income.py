"""Defensive filter: `fixed_expense_entry` finders never return rows with
`category=income`.

Income belongs in `user_income_history`. Schema-level guards already prevent
income from entering `fixed_expense_entry` via tools, but legacy data or any
future bypass must not leak into list/forecast/match flows. Each test seeds
one income row alongside real outflows and asserts it is filtered out.
"""

from datetime import date
from decimal import Decimal
from uuid import uuid4

from sqlalchemy.orm import Session

from polaris.expenses.repository import FixedExpenseEntryRepository
from polaris.forecasts.service import ForecastsService
from polaris.infra.db.models.fixed_expense_entry import FixedExpenseEntryModel


def _seed_entry(
    session: Session,
    *,
    description: str,
    category: str,
    reference_month: str = "2026-05",
    due_date: date = date(2026, 5, 10),
    value: Decimal = Decimal("100.00"),
    paid: bool = False,
) -> FixedExpenseEntryModel:
    row = FixedExpenseEntryModel(
        id=str(uuid4()),
        template_id=None,
        reference_month=reference_month,
        description=description,
        category=category,
        value=value,
        due_date=due_date,
        paid=paid,
    )
    session.add(row)
    session.flush()
    return row


def test_find_unpaid_in_month_excludes_income(integration_db_session: Session):
    _seed_entry(integration_db_session, description="Aluguel", category="other")
    _seed_entry(
        integration_db_session,
        description="Salário",
        category="income",
        value=Decimal("30000.00"),
        due_date=date(2026, 5, 7),
    )
    repo = FixedExpenseEntryRepository(integration_db_session)
    rows = repo.find_unpaid_in_month("2026-05")
    descriptions = {r.description for r in rows}
    assert descriptions == {"Aluguel"}


def test_find_open_by_description_excludes_income(integration_db_session: Session):
    _seed_entry(
        integration_db_session,
        description="Salário",
        category="income",
        value=Decimal("30000.00"),
    )
    repo = FixedExpenseEntryRepository(integration_db_session)
    matches = repo.find_open_by_description("Salário", "2026-05")
    assert matches == []


def test_find_in_month_by_description_excludes_income(integration_db_session: Session):
    _seed_entry(
        integration_db_session,
        description="Salário",
        category="income",
        value=Decimal("30000.00"),
    )
    repo = FixedExpenseEntryRepository(integration_db_session)
    matches = repo.find_in_month_by_description("Salário", "2026-05")
    assert matches == []


def test_find_in_range_by_description_excludes_income(integration_db_session: Session):
    _seed_entry(
        integration_db_session,
        description="Salário",
        category="income",
        value=Decimal("30000.00"),
        reference_month="2026-04",
        due_date=date(2026, 4, 7),
    )
    _seed_entry(
        integration_db_session,
        description="Salário",
        category="income",
        value=Decimal("30000.00"),
        reference_month="2026-05",
        due_date=date(2026, 5, 7),
    )
    repo = FixedExpenseEntryRepository(integration_db_session)
    matches = repo.find_in_range_by_description(
        "Salário", since_month="2026-01", until_month="2026-12"
    )
    assert matches == []


def test_forecast_month_close_does_not_count_income(integration_db_session: Session):
    """Reproduces the production bug: legacy income row in fixed_expense_entry
    inflated `outflows_remaining` by R$30k, turning projected balance negative."""
    _seed_entry(
        integration_db_session,
        description="Aluguel",
        category="other",
        value=Decimal("2000.00"),
        due_date=date(2026, 5, 10),
    )
    _seed_entry(
        integration_db_session,
        description="Salário",
        category="income",
        value=Decimal("30000.00"),
        due_date=date(2026, 5, 7),
    )
    forecast = ForecastsService(integration_db_session).forecast_month_close(
        reference_date=date(2026, 5, 1)
    )
    assert forecast.outflows_remaining == Decimal("2000.00")
    assert forecast.open_fixed_expenses_count == 1
