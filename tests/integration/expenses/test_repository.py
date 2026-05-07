from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from polaris.expenses.domain.fixed_expense_template import FixedExpenseTemplate
from polaris.expenses.repository import FixedExpenseTemplateRepository
from polaris.infra.db.enums import ExpenseKind
from polaris.infra.db.models.fixed_expense_template import FixedExpenseTemplateModel


def _entity(
    description: str,
    *,
    default_value: Decimal = Decimal("100"),
    active: bool = True,
    due_day: int = 5,
    template_id: str | None = None,
    ingestion_id: str | None = None,
) -> FixedExpenseTemplate:
    return FixedExpenseTemplate(
        id=template_id,
        description=description,
        category="other",
        due_day=due_day,
        default_value=default_value,
        kind=ExpenseKind.recurring,
        subscription_subcategory=None,
        commitment_id=None,
        active=active,
        created_at=None,
        disabled_at=None,
        ingestion_id=ingestion_id,
    )


def test_upsert_creates_template(integration_db_session: Session):
    repo = FixedExpenseTemplateRepository(integration_db_session)
    saved = repo.upsert(_entity("Aluguel", default_value=Decimal("2500")))
    assert saved.id is not None
    assert saved.description == "Aluguel"
    assert saved.default_value == Decimal("2500")
    assert saved.created_at is not None


def test_upsert_updates_existing_by_lower_description(
    integration_db_session: Session,
):
    repo = FixedExpenseTemplateRepository(integration_db_session)
    first = repo.upsert(_entity("Aluguel", default_value=Decimal("2500")))
    second = repo.upsert(_entity("aluguel", default_value=Decimal("2700")))
    assert first.id == second.id
    assert second.default_value == Decimal("2700")
    count = integration_db_session.scalar(
        select(func.count()).select_from(FixedExpenseTemplateModel)
    )
    assert count == 1


def test_list_active_excludes_disabled(integration_db_session: Session):
    repo = FixedExpenseTemplateRepository(integration_db_session)
    repo.upsert(_entity("Aluguel"))
    inactive = repo.upsert(_entity("Internet", active=False))
    actives = repo.list_active()
    descriptions = {t.description for t in actives}
    assert "Aluguel" in descriptions
    assert "Internet" not in descriptions
    assert inactive.active is False


def test_list_all_returns_active_and_inactive(integration_db_session: Session):
    repo = FixedExpenseTemplateRepository(integration_db_session)
    repo.upsert(_entity("Aluguel"))
    repo.upsert(_entity("Internet", active=False))
    all_ = repo.list_all()
    assert {t.description for t in all_} == {"Aluguel", "Internet"}


def test_find_by_description_case_insensitive(integration_db_session: Session):
    repo = FixedExpenseTemplateRepository(integration_db_session)
    repo.upsert(_entity("Aluguel"))
    found = repo.find_by_description("ALUGUEL")
    assert found is not None
    assert found.description == "Aluguel"


def test_find_by_description_returns_none_when_missing(
    integration_db_session: Session,
):
    repo = FixedExpenseTemplateRepository(integration_db_session)
    assert repo.find_by_description("Nonexistent") is None


def test_save_updates_existing_by_id(integration_db_session: Session):
    repo = FixedExpenseTemplateRepository(integration_db_session)
    saved = repo.upsert(_entity("Aluguel", default_value=Decimal("2500")))
    saved.default_value = Decimal("2800")
    persisted = repo.save(saved)
    assert persisted.id == saved.id
    assert persisted.default_value == Decimal("2800")
    count = integration_db_session.scalar(
        select(func.count()).select_from(FixedExpenseTemplateModel)
    )
    assert count == 1


def test_save_falls_back_to_upsert_when_id_missing(
    integration_db_session: Session,
):
    repo = FixedExpenseTemplateRepository(integration_db_session)
    saved = repo.save(_entity("Aluguel"))
    assert saved.id is not None
    assert repo.find_by_description("Aluguel").id == saved.id


def test_upsert_attaches_ingestion_id(integration_db_session: Session, ingestion_id: str):
    repo = FixedExpenseTemplateRepository(integration_db_session)
    saved = repo.upsert(_entity("Aluguel", ingestion_id=ingestion_id))
    assert saved.ingestion_id == ingestion_id
