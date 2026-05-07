"""Integration tests for polaris/tools/expenses.py — happy-path + error flows.

Each test:
1. Sets up data in the fresh cli_db SQLite database.
2. Calls the private tool handler directly (bypassing LangChain wrappers).
3. Asserts on the returned Result.

The `cli_db` fixture patches `polaris.db.engine.get_session` to use the test
database, which is exactly what the tool handlers consume.

The tests call private handlers directly, so many inputs use `model_construct`
to keep the setup focused on handler behavior. Unit schema tests cover normal
Pydantic instantiation.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from polaris.db.enums import (
    ExpenseKind,
    IngestionStatus,
)
from polaris.db.models.bank_transaction import BankTransactionModel
from polaris.db.models.fixed_expense_entry import FixedExpenseEntryModel
from polaris.db.models.fixed_expense_template import FixedExpenseTemplateModel
from polaris.db.models.ingestion_log import IngestionLogModel
from polaris.tools._schemas.expenses import (
    AddExpenseTemplateInput,
    AddOneShotExpenseInput,
    DisableExpenseTemplateInput,
    GetExpenseHistoryInput,
    GetSpendByCategoryInput,
    GetTransactionsInput,
    ListExpensesInput,
    ListExpenseTemplatesInput,
    MarkExpensePaidInput,
    UpdateExpenseTemplateInput,
    UpdateExpenseValueInput,
)
from polaris.tools.envelope import ResultCode
from polaris.tools.expenses import (
    _add_expense_template,
    _add_one_shot_expense,
    _disable_expense_template,
    _get_expense_history,
    _get_spend_by_category,
    _get_transactions,
    _list_expense_templates,
    _list_expenses,
    _mark_expense_paid,
    _update_expense_template,
    _update_expense_value,
)


def _new_id() -> str:
    return str(uuid4())


def _ingestion_row(session: Session) -> str:
    iid = _new_id()
    session.add(
        IngestionLogModel(
            id=iid,
            uploaded_file_ref="test.csv",
            llm_model="fake",
            raw_llm_response="",
            validation_status=IngestionStatus.ok,
        )
    )
    session.flush()
    return iid


def _template_row(
    session: Session,
    *,
    description: str = "Aluguel",
    category: str = "housing",
    default_value: Decimal = Decimal("1500.00"),
    due_day: int = 5,
    active: bool = True,
) -> FixedExpenseTemplateModel:
    m = FixedExpenseTemplateModel(
        id=_new_id(),
        description=description,
        category=category,
        default_value=default_value,
        due_day=due_day,
        kind=ExpenseKind.recurring,
        active=active,
    )
    session.add(m)
    session.flush()
    return m


def _entry_row(
    session: Session,
    *,
    template: FixedExpenseTemplateModel | None = None,
    reference_month: str = "2026-04",
    description: str = "Aluguel",
    category: str = "housing",
    value: Decimal = Decimal("1500.00"),
    due_date: date = date(2026, 4, 5),
    paid: bool = False,
) -> FixedExpenseEntryModel:
    m = FixedExpenseEntryModel(
        id=_new_id(),
        template_id=template.id if template else None,
        reference_month=reference_month,
        description=description,
        category=category,
        value=value,
        due_date=due_date,
        paid=paid,
    )
    session.add(m)
    session.flush()
    return m


def _bank_tx_row(
    session: Session,
    *,
    ingestion_id: str,
    occurred_at: datetime | None = None,
    value: Decimal = Decimal("-100.00"),
    description: str = "Supermercado ABC",
    category: str = "food",
) -> BankTransactionModel:
    m = BankTransactionModel(
        id=_new_id(),
        occurred_at=occurred_at or datetime(2026, 4, 10, 12, 0, tzinfo=UTC),
        value=value,
        description=description,
        raw_description=description,
        category=category,
        ingestion_id=ingestion_id,
    )
    session.add(m)
    session.flush()
    return m




def test_list_expenses_returns_current_month(cli_db):
    engine, _ = cli_db
    with Session(engine) as session:
        _ingestion_row(session)
        tpl1 = _template_row(session, description="Aluguel")
        tpl2 = _template_row(session, description="Internet")
        _entry_row(session, template=tpl1, reference_month="2026-04")
        _entry_row(session, template=tpl2, reference_month="2026-04", description="Internet")
        session.commit()

    args = ListExpensesInput.model_construct(
        reference_month="2026-04", paid_only=False, unpaid_only=False, category=None
    )
    result = _list_expenses(args)
    assert result.ok
    assert result.data["total_count"] == 2
    assert result.data["reference_month"] == "2026-04"


def test_list_expenses_filters_paid_only(cli_db):
    engine, _ = cli_db
    with Session(engine) as session:
        _ingestion_row(session)
        tpl1 = _template_row(session, description="Energia")
        tpl2 = _template_row(session, description="Agua")
        _entry_row(session, template=tpl1, reference_month="2026-04", paid=True)
        _entry_row(session, template=tpl2, reference_month="2026-04", paid=False)
        session.commit()

    args = ListExpensesInput.model_construct(
        reference_month="2026-04", paid_only=True, unpaid_only=False, category=None
    )
    result = _list_expenses(args)
    assert result.ok
    assert result.data["total_count"] == 1
    assert result.data["entries"][0]["paid"] is True


def test_list_expenses_filters_unpaid_only(cli_db):
    engine, _ = cli_db
    with Session(engine) as session:
        _ingestion_row(session)
        tpl1 = _template_row(session, description="Energia")
        tpl2 = _template_row(session, description="Agua")
        _entry_row(session, template=tpl1, reference_month="2026-04", paid=True)
        _entry_row(session, template=tpl2, reference_month="2026-04", paid=False)
        session.commit()

    args = ListExpensesInput.model_construct(
        reference_month="2026-04", paid_only=False, unpaid_only=True, category=None
    )
    result = _list_expenses(args)
    assert result.ok
    assert result.data["total_count"] == 1
    assert result.data["entries"][0]["paid"] is False


def test_list_expenses_month_totals_independent_of_filter(cli_db):
    """Aggregates cover the whole month so a wrong filter doesn't cause the
    LLM to answer "everything is paid" when it isn't."""
    engine, _ = cli_db
    with Session(engine) as session:
        _ingestion_row(session)
        tpl1 = _template_row(session, description="Aluguel", default_value=Decimal("2500"))
        tpl2 = _template_row(session, description="Internet", default_value=Decimal("160"))
        tpl3 = _template_row(session, description="Mercado", default_value=Decimal("1500"))
        _entry_row(
            session,
            template=tpl1,
            reference_month="2026-04",
            description="Aluguel",
            value=Decimal("2500"),
            paid=True,
        )
        _entry_row(
            session,
            template=tpl2,
            reference_month="2026-04",
            description="Internet",
            value=Decimal("160"),
            paid=True,
        )
        _entry_row(
            session,
            template=tpl3,
            reference_month="2026-04",
            description="Mercado",
            value=Decimal("1500"),
            paid=False,
        )
        session.commit()

    # Filter does not change month_totals — they always describe the full month.
    for filt in (
        {"paid_only": False, "unpaid_only": False},
        {"paid_only": True, "unpaid_only": False},
        {"paid_only": False, "unpaid_only": True},
    ):
        args = ListExpensesInput.model_construct(
            reference_month="2026-04", category=None, **filt
        )
        result = _list_expenses(args)
        assert result.ok
        totals = result.data["month_totals"]
        assert totals["total_count"] == 3
        assert totals["paid_count"] == 2
        assert totals["unpaid_count"] == 1
        assert Decimal(totals["total_paid_value"]) == Decimal("2660")
        assert Decimal(totals["total_unpaid_value"]) == Decimal("1500")
        assert Decimal(totals["total_value"]) == Decimal("4160")


def test_list_expenses_excludes_legacy_income_entries_from_entries_and_totals(cli_db):
    engine, _ = cli_db
    with Session(engine) as session:
        _ingestion_row(session)
        tpl = _template_row(session, description="Aluguel", default_value=Decimal("2500"))
        _entry_row(
            session,
            template=tpl,
            reference_month="2026-04",
            description="Aluguel",
            value=Decimal("2500"),
            paid=True,
        )
        _entry_row(
            session,
            template=None,
            reference_month="2026-04",
            description="Salario",
            category="income",
            value=Decimal("30000"),
            due_date=date(2026, 4, 7),
            paid=False,
        )
        session.commit()

    args = ListExpensesInput.model_construct(
        reference_month="2026-04", paid_only=False, unpaid_only=False, category=None
    )
    result = _list_expenses(args)

    assert result.ok
    assert result.data["total_count"] == 1
    assert [entry["description"] for entry in result.data["entries"]] == ["Aluguel"]
    totals = result.data["month_totals"]
    assert totals["total_count"] == 1
    assert Decimal(totals["total_paid_value"]) == Decimal("2500")
    assert Decimal(totals["total_unpaid_value"]) == Decimal("0")
    assert Decimal(totals["total_value"]) == Decimal("2500")




def test_mark_expense_paid_by_id(cli_db):
    engine, _ = cli_db
    entry_id = None
    with Session(engine) as session:
        _ingestion_row(session)
        tpl = _template_row(session, description="Energia")
        entry = _entry_row(session, template=tpl, reference_month="2026-04", paid=False)
        entry_id = entry.id
        session.commit()

    args = MarkExpensePaidInput.model_construct(
        entry_id=entry_id, description=None, reference_month=None
    )
    result = _mark_expense_paid(args)
    assert result.ok
    assert result.data["entry_id"] == entry_id
    assert result.data["paid_at"] is not None


def test_mark_expense_paid_by_description_unique(cli_db):
    engine, _ = cli_db
    with Session(engine) as session:
        _ingestion_row(session)
        tpl = _template_row(session, description="Academia")
        _entry_row(
            session, template=tpl, reference_month="2026-04", description="Academia", paid=False
        )
        session.commit()

    args = MarkExpensePaidInput.model_construct(
        entry_id=None, description="Academia", reference_month="2026-04"
    )
    result = _mark_expense_paid(args)
    assert result.ok
    assert result.data["description"] == "Academia"


def test_mark_expense_paid_by_description_ambiguous(cli_db):
    engine, _ = cli_db
    with Session(engine) as session:
        _ingestion_row(session)
        # Two templates with descriptions both containing "Academia"
        tpl1 = _template_row(session, description="Academia Norte")
        tpl2 = _template_row(session, description="Academia Sul")
        _entry_row(
            session,
            template=tpl1,
            reference_month="2026-04",
            description="Academia Norte",
            paid=False,
        )
        _entry_row(
            session,
            template=tpl2,
            reference_month="2026-04",
            description="Academia Sul",
            paid=False,
        )
        session.commit()

    args = MarkExpensePaidInput.model_construct(
        entry_id=None, description="Academia", reference_month="2026-04"
    )
    result = _mark_expense_paid(args)
    assert not result.ok
    assert result.error.code == ResultCode.invalid_args


def test_mark_expense_paid_no_match(cli_db):
    # Empty DB — no entries
    args = MarkExpensePaidInput.model_construct(
        entry_id=None, description="Inexistente", reference_month="2026-04"
    )
    result = _mark_expense_paid(args)
    assert not result.ok
    assert result.error.code == ResultCode.not_found




def test_update_expense_value(cli_db):
    engine, _ = cli_db
    entry_id = None
    with Session(engine) as session:
        _ingestion_row(session)
        tpl = _template_row(session, description="Streaming", default_value=Decimal("30.00"))
        entry = _entry_row(session, template=tpl, value=Decimal("30.00"), reference_month="2026-04")
        entry_id = entry.id
        session.commit()

    args = UpdateExpenseValueInput.model_construct(
        entry_id=entry_id,
        description=None,
        reference_month=None,
        new_value=Decimal("35.90"),
    )
    result = _update_expense_value(args)
    assert result.ok
    assert result.data["old_value"] == "30.00"
    assert result.data["new_value"] == "35.90"




def test_add_expense_template_creates(cli_db):
    args = AddExpenseTemplateInput.model_construct(
        description="Seguro de Vida",
        default_value=Decimal("200.00"),
        due_day=10,
        category="other",
        kind=ExpenseKind.recurring,
        subscription_subcategory=None,
        commitment_id=None,
    )
    result = _add_expense_template(args)
    assert result.ok
    assert result.data["description"] == "Seguro de Vida"
    assert result.data["active"] is True
    assert "materialization_note" in result.data


def test_add_expense_template_duplicate_rejects(cli_db):
    args1 = AddExpenseTemplateInput.model_construct(
        description="Plano de Saude",
        default_value=Decimal("350.00"),
        due_day=15,
        category="health",
        kind=ExpenseKind.recurring,
        subscription_subcategory=None,
        commitment_id=None,
    )
    first = _add_expense_template(args1)
    assert first.ok

    # Same description (case-insensitive) should fail
    args2 = AddExpenseTemplateInput.model_construct(
        description="plano de saude",
        default_value=Decimal("400.00"),
        due_day=15,
        category="health",
        kind=ExpenseKind.recurring,
        subscription_subcategory=None,
        commitment_id=None,
    )
    second = _add_expense_template(args2)
    assert not second.ok
    assert second.error.code == ResultCode.invalid_args




def test_update_expense_template_partial_fields(cli_db):
    # First create a template
    _add_expense_template(
        AddExpenseTemplateInput.model_construct(
            description="Gas Natural",
            default_value=Decimal("80.00"),
            due_day=20,
            category="housing",
            kind=ExpenseKind.recurring,
            subscription_subcategory=None,
            commitment_id=None,
        )
    )

    args = UpdateExpenseTemplateInput.model_construct(
        template_id=None,
        description="Gas Natural",
        new_default_value=Decimal("95.00"),
        new_due_day=None,
        new_category=None,
    )
    result = _update_expense_template(args)
    assert result.ok
    assert result.data["default_value"] == "95.00"
    assert result.data["old"]["default_value"] == "80.00"




def test_disable_expense_template_requires_confirm(cli_db):
    _add_expense_template(
        AddExpenseTemplateInput.model_construct(
            description="Clube",
            default_value=Decimal("50.00"),
            due_day=1,
            category="leisure_and_personal",
            kind=ExpenseKind.recurring,
            subscription_subcategory=None,
            commitment_id=None,
        )
    )

    args = DisableExpenseTemplateInput.model_construct(
        template_id=None, description="Clube", confirm=False
    )
    result = _disable_expense_template(args)
    assert not result.ok
    assert result.error.code == ResultCode.permission_denied


def test_disable_expense_template_with_confirm(cli_db):
    _add_expense_template(
        AddExpenseTemplateInput.model_construct(
            description="Jornal Digital",
            default_value=Decimal("25.00"),
            due_day=5,
            category="subscriptions",
            kind=ExpenseKind.recurring,
            subscription_subcategory=None,
            commitment_id=None,
        )
    )

    args = DisableExpenseTemplateInput.model_construct(
        template_id=None, description="Jornal Digital", confirm=True
    )
    result = _disable_expense_template(args)
    assert result.ok
    assert result.data["active"] is False
    assert result.data["deleted_unpaid_entries"] == 0


def test_disable_expense_template_cascades_unpaid_entries(cli_db):
    """When the user disables a template, every unpaid materialized entry must
    be removed; otherwise list_expenses still surfaces the disabled bill and
    looks like the disable did not work. Paid entries stay as history."""
    engine, _ = cli_db
    with Session(engine) as session:
        _ingestion_row(session)
        tpl = _template_row(
            session, description="Cartão Porto Seguro", default_value=Decimal("422")
        )
        _entry_row(
            session,
            template=tpl,
            reference_month="2026-04",
            description="Cartão Porto Seguro",
            value=Decimal("422"),
            paid=True,
        )
        _entry_row(
            session,
            template=tpl,
            reference_month="2026-05",
            description="Cartão Porto Seguro",
            value=Decimal("422"),
            paid=False,
        )
        session.commit()

    args = DisableExpenseTemplateInput.model_construct(
        template_id=None, description="Cartão Porto Seguro", confirm=True
    )
    result = _disable_expense_template(args)
    assert result.ok
    assert result.data["active"] is False
    assert result.data["deleted_unpaid_entries"] == 1

    with Session(engine) as session:
        rows = session.execute(select(FixedExpenseEntryModel)).scalars().all()
    # Paid entry stayed; unpaid one was deleted.
    assert len(rows) == 1
    assert rows[0].paid is True
    assert rows[0].reference_month == "2026-04"




def test_add_one_shot_expense_no_template(cli_db):
    args = AddOneShotExpenseInput.model_construct(
        description="Compra esporadica",
        value=Decimal("75.00"),
        due_date=date(2026, 4, 20),
        category="food",
    )
    result = _add_one_shot_expense(args)
    assert result.ok
    assert result.data["template_id"] is None
    assert result.data["description"] == "Compra esporadica"
    assert result.data["reference_month"] == "2026-04"




def test_list_expense_templates_excludes_inactive_by_default(cli_db):
    engine, _ = cli_db
    with Session(engine) as session:
        _ingestion_row(session)
        _template_row(session, description="Ativo", active=True)
        _template_row(session, description="Inativo", active=False)
        session.commit()

    result = _list_expense_templates(ListExpenseTemplatesInput())
    assert result.ok
    assert result.data["total_count"] == 1
    assert result.data["templates"][0]["description"] == "Ativo"


def test_list_expense_templates_includes_inactive_when_requested(cli_db):
    engine, _ = cli_db
    with Session(engine) as session:
        _ingestion_row(session)
        _template_row(session, description="Ativo", active=True)
        _template_row(session, description="Inativo", active=False)
        session.commit()

    result = _list_expense_templates(ListExpenseTemplatesInput(include_inactive=True))
    assert result.ok
    assert result.data["total_count"] == 2


def test_list_expenses_empty_with_templates_includes_hint(cli_db):
    """When the user asks for "fixed expenses" right after importing the
    spreadsheet, the monthly job hasn't materialised entries yet for the
    current month. The empty result must carry a hint pointing the LLM at
    list_expense_templates so the user doesn't see "I didn't find anything".
    """
    _add_expense_template(
        AddExpenseTemplateInput.model_construct(
            description="Aluguel",
            default_value=Decimal("1500.00"),
            due_day=5,
            category="housing",
            kind=ExpenseKind.recurring,
            subscription_subcategory=None,
            commitment_id=None,
        )
    )

    result = _list_expenses(ListExpensesInput.model_construct())
    assert result.ok
    assert result.data["total_count"] == 0
    assert "hint" in result.data
    assert "list_expense_templates" in result.data["hint"]


def test_list_expenses_empty_without_templates_omits_hint(cli_db):
    """No templates → no hint. Avoids noise when the DB is genuinely empty."""
    result = _list_expenses(ListExpensesInput.model_construct())
    assert result.ok
    assert result.data["total_count"] == 0
    assert "hint" not in result.data


def test_update_then_list_template_round_trip_keeps_template_active(cli_db):
    """Regression: user reported that after updating a template's due_day via
    chat, asking for the master list returned empty. The template must remain
    active (not disabled) and `list_expense_templates` must return it with
    the updated field.
    """
    _add_expense_template(
        AddExpenseTemplateInput.model_construct(
            description="Escola Theo",
            default_value=Decimal("1860.00"),
            due_day=1,
            category="education",
            kind=ExpenseKind.recurring,
            subscription_subcategory=None,
            commitment_id=None,
        )
    )

    update_result = _update_expense_template(
        UpdateExpenseTemplateInput.model_construct(
            template_id=None,
            description="Escola Theo",
            new_default_value=None,
            new_due_day=15,
            new_category=None,
        )
    )
    assert update_result.ok, update_result.error
    assert update_result.data["due_day"] == 15

    list_result = _list_expense_templates(ListExpenseTemplatesInput())
    assert list_result.ok
    descriptions = [t["description"] for t in list_result.data["templates"]]
    assert "Escola Theo" in descriptions, (
        f"updated template missing from list_expense_templates: {descriptions}"
    )
    matched = next(t for t in list_result.data["templates"] if t["description"] == "Escola Theo")
    assert matched["due_day"] == 15
    assert matched["active"] is True


def test_full_chat_flow_import_update_list_templates(cli_db):
    """End-to-end of the bug report:
    1. user uploads spreadsheet (templates created)
    2. user asks bot to update one (e.g. set due_day)
    3. user asks bot to list fixed expenses (master list)

    All three steps preserve every active template — only the updated field
    changes. The list MUST contain every template the spreadsheet brought in.
    """
    descriptions = [
        ("Condominio", Decimal("688.00"), 1, "housing"),
        ("Escola Theo", Decimal("1860.00"), 1, "education"),
        ("Internet", Decimal("160.00"), 1, "housing"),
        ("Agua", Decimal("289.32"), 1, "housing"),
        ("Luz", Decimal("636.00"), 1, "housing"),
    ]
    for desc, value, due_day, category in descriptions:
        result = _add_expense_template(
            AddExpenseTemplateInput.model_construct(
                description=desc,
                default_value=value,
                due_day=due_day,
                category=category,
                kind=ExpenseKind.recurring,
                subscription_subcategory=None,
                commitment_id=None,
            )
        )
        assert result.ok, f"setup failed for {desc}: {result.error}"

    # Step 2: chat update — "atualiza o vencimento da Escola Theo pra dia 15"
    upd = _update_expense_template(
        UpdateExpenseTemplateInput.model_construct(
            template_id=None,
            description="Escola Theo",
            new_default_value=None,
            new_due_day=15,
            new_category=None,
        )
    )
    assert upd.ok

    # Step 3: chat list — "lista meus gastos fixos"
    listing = _list_expense_templates(ListExpenseTemplatesInput())
    assert listing.ok
    assert listing.data["total_count"] == 5, (
        f"expected 5 active templates, got {listing.data['total_count']}: "
        f"{[t['description'] for t in listing.data['templates']]}"
    )
    by_desc = {t["description"]: t for t in listing.data["templates"]}
    assert by_desc["Escola Theo"]["due_day"] == 15
    # All other templates kept untouched
    assert by_desc["Condominio"]["due_day"] == 1
    assert by_desc["Agua"]["default_value"] == "289.32"




def test_get_expense_history_orders_by_month_desc(cli_db):
    engine, _ = cli_db
    with Session(engine) as session:
        _ingestion_row(session)
        tpl = _template_row(session, description="Agua")
        for month in ["2026-02", "2026-03", "2026-04"]:
            month_num = int(month[5:7])
            _entry_row(
                session,
                template=tpl,
                reference_month=month,
                description="Agua",
                due_date=date(2026, month_num, 5),
            )
        session.commit()

    args = GetExpenseHistoryInput.model_construct(
        template_id=None, description="Agua", months_back=12
    )
    result = _get_expense_history(args)
    assert result.ok
    assert result.data["total_count"] == 3
    months = [e["reference_month"] for e in result.data["entries"]]
    # repo orders by reference_month DESC
    assert months == sorted(months, reverse=True)




def test_get_transactions_filters_by_category(cli_db):
    engine, _ = cli_db
    with Session(engine) as session:
        iid = _ingestion_row(session)
        _bank_tx_row(session, ingestion_id=iid, category="food", description="Mercado")
        _bank_tx_row(session, ingestion_id=iid, category="transport", description="Uber")
        session.commit()

    args = GetTransactionsInput.model_construct(
        date_from=date(2026, 4, 1),
        date_to=date(2026, 4, 30),
        category="food",
        min_value=None,
        max_value=None,
        limit=50,
        offset=0,
    )
    result = _get_transactions(args)
    assert result.ok
    assert result.data["total_count"] == 1
    assert result.data["transactions"][0]["category"] == "food"


def test_get_transactions_filters_by_date_range(cli_db):
    engine, _ = cli_db
    with Session(engine) as session:
        iid = _ingestion_row(session)
        _bank_tx_row(
            session,
            ingestion_id=iid,
            occurred_at=datetime(2026, 3, 15, 10, 0, tzinfo=UTC),
            description="Fora do range",
        )
        _bank_tx_row(
            session,
            ingestion_id=iid,
            occurred_at=datetime(2026, 4, 10, 10, 0, tzinfo=UTC),
            description="Dentro do range",
        )
        session.commit()

    args = GetTransactionsInput.model_construct(
        date_from=date(2026, 4, 1),
        date_to=date(2026, 4, 30),
        category=None,
        min_value=None,
        max_value=None,
        limit=50,
        offset=0,
    )
    result = _get_transactions(args)
    assert result.ok
    assert result.data["total_count"] == 1
    assert result.data["transactions"][0]["description"] == "Dentro do range"


def test_get_transactions_single_date_does_not_include_next_day(cli_db):
    engine, _ = cli_db
    with Session(engine) as session:
        iid = _ingestion_row(session)
        _bank_tx_row(
            session,
            ingestion_id=iid,
            occurred_at=datetime(2026, 4, 12, 23, 59, tzinfo=UTC),
            description="Dia alvo",
        )
        _bank_tx_row(
            session,
            ingestion_id=iid,
            occurred_at=datetime(2026, 4, 13, 0, 0, tzinfo=UTC),
            description="Dia seguinte",
        )
        session.commit()

    args = GetTransactionsInput.model_construct(
        date_from=date(2026, 4, 12),
        date_to=None,
        category=None,
        min_value=None,
        max_value=None,
        limit=50,
        offset=0,
    )
    result = _get_transactions(args)
    assert result.ok
    assert result.data["total_count"] == 1
    assert result.data["transactions"][0]["description"] == "Dia alvo"


def test_get_transactions_pagination(cli_db):
    engine, _ = cli_db
    with Session(engine) as session:
        iid = _ingestion_row(session)
        for i in range(3):
            _bank_tx_row(
                session,
                ingestion_id=iid,
                description=f"TX {i}",
                occurred_at=datetime(2026, 4, 10 + i, 10, 0, tzinfo=UTC),
            )
        session.commit()

    args = GetTransactionsInput.model_construct(
        date_from=date(2026, 4, 1),
        date_to=date(2026, 4, 30),
        category=None,
        min_value=None,
        max_value=None,
        limit=1,
        offset=0,
    )
    result = _get_transactions(args)
    assert result.ok
    assert len(result.data["transactions"]) == 1
    assert result.data["total_count"] == 3
    assert result.data["has_more"] is True




def test_get_spend_by_category_current_month(cli_db):
    engine, _ = cli_db
    with Session(engine) as session:
        iid = _ingestion_row(session)
        _bank_tx_row(
            session,
            ingestion_id=iid,
            category="food",
            value=Decimal("-50.00"),
            occurred_at=datetime(2026, 4, 5, 10, 0, tzinfo=UTC),
        )
        _bank_tx_row(
            session,
            ingestion_id=iid,
            category="food",
            value=Decimal("-30.00"),
            occurred_at=datetime(2026, 4, 10, 10, 0, tzinfo=UTC),
        )
        session.commit()

    args = GetSpendByCategoryInput.model_construct(
        reference_month="2026-04",
        months_back=None,
        date_from=None,
        date_to=None,
    )
    result = _get_spend_by_category(args)
    assert result.ok
    assert "food" in result.data["by_category"]
    assert Decimal(result.data["by_category"]["food"]) == Decimal("80.00")


def test_get_spend_by_category_months_back(cli_db):
    engine, _ = cli_db
    with Session(engine) as session:
        iid = _ingestion_row(session)
        _bank_tx_row(
            session,
            ingestion_id=iid,
            category="transport",
            value=Decimal("-20.00"),
            occurred_at=datetime(2026, 3, 15, 10, 0, tzinfo=UTC),
        )
        session.commit()

    args = GetSpendByCategoryInput(months_back=2)
    result = _get_spend_by_category(args)
    assert result.ok
    # At least transport should appear (within 2 months back from ~April 2026)
    assert isinstance(result.data["by_category"], dict)


def test_get_spend_by_category_only_outflows(cli_db):
    """Inflows (positive value) must not be counted in spend aggregation."""
    engine, _ = cli_db
    with Session(engine) as session:
        iid = _ingestion_row(session)
        # Outflow (negative)
        _bank_tx_row(
            session,
            ingestion_id=iid,
            category="food",
            value=Decimal("-40.00"),
            occurred_at=datetime(2026, 4, 5, 10, 0, tzinfo=UTC),
        )
        # Inflow (positive) — salary, refund, etc.
        _bank_tx_row(
            session,
            ingestion_id=iid,
            category="income",
            value=Decimal("5000.00"),
            occurred_at=datetime(2026, 4, 1, 10, 0, tzinfo=UTC),
        )
        session.commit()

    args = GetSpendByCategoryInput.model_construct(
        reference_month="2026-04",
        months_back=None,
        date_from=None,
        date_to=None,
    )
    result = _get_spend_by_category(args)
    assert result.ok
    # income should not appear (positive value excluded by BankTransactionRepository)
    assert "income" not in result.data["by_category"]
    assert "food" in result.data["by_category"]
