"""Integration tests for the `correct_transaction_category` tool.

Covers:
- bank_transaction source type
- credit_card_invoice_line source type (resolves to credit_card_purchase)
- fixed_expense_entry source type with propagation to template + future entries
- cache is always written as `user_correction`
- invalid record_id returns not_found

Note: uses `Model.model_construct(...)` because these tests exercise the
private handler directly; unit schema tests cover normal Pydantic validation.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from polaris.classification import normalize_description
from polaris.db.enums import (
    CreditCardBrand,
    ExpenseKind,
    IngestionStatus,
    InvoiceStatus,
)
from polaris.db.models.bank_transaction import BankTransactionModel
from polaris.db.models.credit_card import CreditCardModel
from polaris.db.models.credit_card_invoice import CreditCardInvoiceModel
from polaris.db.models.credit_card_invoice_line import CreditCardInvoiceLineModel
from polaris.db.models.credit_card_purchase import CreditCardPurchaseModel
from polaris.db.models.fixed_expense_entry import FixedExpenseEntryModel
from polaris.db.models.fixed_expense_template import FixedExpenseTemplateModel
from polaris.db.models.ingestion_log import IngestionLogModel
from polaris.db.models.transaction_category_cache import TransactionCategoryCacheModel
from polaris.tools._schemas.expenses import CorrectTransactionCategoryInput
from polaris.tools.envelope import ResultCode
from polaris.tools.expenses import _correct_transaction_category

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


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


def _bank_tx(
    session: Session,
    *,
    ingestion_id: str,
    description: str = "Supermercado ABC",
    category: str = "other",
    value: Decimal = Decimal("-80.00"),
) -> BankTransactionModel:
    m = BankTransactionModel(
        id=_new_id(),
        occurred_at=datetime(2026, 4, 10, 12, 0, tzinfo=UTC),
        value=value,
        description=description,
        raw_description=description,
        category=category,
        ingestion_id=ingestion_id,
    )
    session.add(m)
    session.flush()
    return m


def _credit_card(session: Session, *, nickname: str = "MasterCard") -> CreditCardModel:
    m = CreditCardModel(
        id=_new_id(),
        nickname=nickname,
        brand=CreditCardBrand.mastercard,
    )
    session.add(m)
    session.flush()
    return m


def _purchase(
    session: Session,
    *,
    card_id: str,
    description: str = "Amazon Prime",
    category: str = "other",
) -> CreditCardPurchaseModel:
    m = CreditCardPurchaseModel(
        id=_new_id(),
        card_id=card_id,
        description=description,
        purchase_date=date(2026, 4, 1),
        total_value=Decimal("14.90"),
        monthly_value=Decimal("14.90"),
        installments_total=1,
        first_installment_month="2026-04",
        last_installment_month="2026-04",
        category=category,
    )
    session.add(m)
    session.flush()
    return m


def _invoice(
    session: Session,
    *,
    card_id: str,
    ingestion_id: str,
    reference_month: str = "2026-04",
) -> CreditCardInvoiceModel:
    m = CreditCardInvoiceModel(
        id=_new_id(),
        card_id=card_id,
        reference_month=reference_month,
        closing_date=date(2026, 4, 20),
        due_date=date(2026, 4, 25),
        total_value=Decimal("14.90"),
        status=InvoiceStatus.draft,
        ingestion_id=ingestion_id,
    )
    session.add(m)
    session.flush()
    return m


def _line(
    session: Session,
    *,
    invoice_id: str,
    purchase_id: str,
    installment_number: int = 1,
    value: Decimal = Decimal("14.90"),
    raw_description: str = "Amazon Prime",
) -> CreditCardInvoiceLineModel:
    m = CreditCardInvoiceLineModel(
        id=_new_id(),
        invoice_id=invoice_id,
        purchase_id=purchase_id,
        installment_number=installment_number,
        value=value,
        raw_description=raw_description,
    )
    session.add(m)
    session.flush()
    return m


def _template(
    session: Session,
    *,
    description: str = "Netflix",
    category: str = "other",
) -> FixedExpenseTemplateModel:
    m = FixedExpenseTemplateModel(
        id=_new_id(),
        description=description,
        category=category,
        default_value=Decimal("50.00"),
        due_day=5,
        kind=ExpenseKind.recurring,
        active=True,
    )
    session.add(m)
    session.flush()
    return m


def _entry(
    session: Session,
    *,
    template: FixedExpenseTemplateModel | None = None,
    reference_month: str,
    description: str = "Netflix",
    category: str = "other",
) -> FixedExpenseEntryModel:
    month_num = int(reference_month[5:7])
    m = FixedExpenseEntryModel(
        id=_new_id(),
        template_id=template.id if template else None,
        reference_month=reference_month,
        description=description,
        category=category,
        value=Decimal("50.00"),
        due_date=date(2026, month_num, 5),
        paid=False,
    )
    session.add(m)
    session.flush()
    return m


def _correct_args(
    *,
    source_type: str,
    record_id: str,
    new_category: str,
    propagate_to_template: bool = True,
) -> CorrectTransactionCategoryInput:
    """Build a CorrectTransactionCategoryInput for direct handler tests."""
    return CorrectTransactionCategoryInput.model_construct(
        source_type=source_type,
        record_id=record_id,
        new_category=new_category,
        propagate_to_template=propagate_to_template,
    )


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def test_correct_category_bank_transaction(cli_db):
    """Correcting a bank_transaction updates category + writes cache row."""
    engine, _ = cli_db
    tx_id = None
    tx_description = None

    with Session(engine) as session:
        iid = _ingestion_row(session)
        tx = _bank_tx(session, ingestion_id=iid, category="other", description="Padaria Pao Vivo")
        tx_id = tx.id
        tx_description = tx.description
        session.commit()

    result = _correct_transaction_category(
        _correct_args(source_type="bank_transaction", record_id=tx_id, new_category="food")
    )

    assert result.ok
    assert result.data["old_category"] == "other"
    assert result.data["new_category"] == "food"
    assert result.data["updated"] == "bank_transaction"
    assert result.data["cache_updated"] is True

    # Verify DB row updated and cache inserted
    with Session(engine) as session:
        row = session.get(BankTransactionModel, tx_id)
        assert row is not None
        assert row.category == "food"

        normalized = normalize_description(tx_description)
        cache = session.get(TransactionCategoryCacheModel, normalized)
        assert cache is not None
        assert cache.category == "food"
        assert cache.source.value == "user_correction"


def test_correct_category_invoice_line_resolves_purchase(cli_db):
    """Correcting via invoice_line_id updates the parent credit_card_purchase."""
    engine, _ = cli_db
    line_id = None
    purchase_id = None

    with Session(engine) as session:
        iid = _ingestion_row(session)
        card = _credit_card(session)
        invoice = _invoice(session, card_id=card.id, ingestion_id=iid)
        p = _purchase(session, card_id=card.id, description="Amazon Prime", category="other")
        ln = _line(session, invoice_id=invoice.id, purchase_id=p.id)
        line_id = ln.id
        purchase_id = p.id
        session.commit()

    result = _correct_transaction_category(
        _correct_args(
            source_type="credit_card_invoice_line",
            record_id=line_id,
            new_category="subscriptions",
        )
    )

    assert result.ok
    assert result.data["updated"] == "credit_card_purchase"
    assert result.data["purchase_id"] == purchase_id
    assert result.data["line_id"] == line_id

    with Session(engine) as session:
        p_row = session.get(CreditCardPurchaseModel, purchase_id)
        assert p_row is not None
        assert p_row.category == "subscriptions"


def test_correct_category_entry_propagates_to_template(cli_db):
    """With propagate=True, template.category and >= current_month entries are updated;
    past entries are NOT changed."""
    engine, _ = cli_db
    entry_current_id = None
    tpl_id = None

    with Session(engine) as session:
        _ingestion_row(session)
        tpl = _template(session, description="Netflix", category="other")
        tpl_id = tpl.id
        _entry(session, template=tpl, reference_month="2026-02", category="other")
        current_entry = _entry(session, template=tpl, reference_month="2026-04", category="other")
        _entry(session, template=tpl, reference_month="2026-06", category="other")
        entry_current_id = current_entry.id
        session.commit()

    result = _correct_transaction_category(
        _correct_args(
            source_type="fixed_expense_entry",
            record_id=entry_current_id,
            new_category="subscriptions",
            propagate_to_template=True,
        )
    )

    assert result.ok
    assert result.data["propagated"] is True
    assert result.data["template_id"] == tpl_id

    with Session(engine) as session:
        # Template updated
        tpl_row = session.get(FixedExpenseTemplateModel, tpl_id)
        assert tpl_row.category == "subscriptions"

        # Current entry updated
        cur = session.get(FixedExpenseEntryModel, entry_current_id)
        assert cur.category == "subscriptions"

        # Future entry (>= current month) updated
        future_rows = session.scalars(
            select(FixedExpenseEntryModel).where(
                FixedExpenseEntryModel.template_id == tpl_id,
                FixedExpenseEntryModel.reference_month == "2026-06",
            )
        ).all()
        assert len(future_rows) == 1
        assert future_rows[0].category == "subscriptions"

        # Past entry NOT updated
        past_rows = session.scalars(
            select(FixedExpenseEntryModel).where(
                FixedExpenseEntryModel.template_id == tpl_id,
                FixedExpenseEntryModel.reference_month == "2026-02",
            )
        ).all()
        assert len(past_rows) == 1
        assert past_rows[0].category == "other"


def test_correct_category_entry_no_propagate_when_flag_false(cli_db):
    """With propagate=False, only the entry itself is changed; template and siblings unchanged."""
    engine, _ = cli_db
    entry_id = None
    tpl_id = None

    with Session(engine) as session:
        _ingestion_row(session)
        tpl = _template(session, description="Spotify", category="other")
        tpl_id = tpl.id
        entry = _entry(session, template=tpl, reference_month="2026-04", category="other")
        entry_id = entry.id
        session.commit()

    result = _correct_transaction_category(
        _correct_args(
            source_type="fixed_expense_entry",
            record_id=entry_id,
            new_category="subscriptions",
            propagate_to_template=False,
        )
    )

    assert result.ok
    assert result.data["propagated"] is False

    with Session(engine) as session:
        # Entry updated
        row = session.get(FixedExpenseEntryModel, entry_id)
        assert row.category == "subscriptions"

        # Template NOT updated
        tpl_row = session.get(FixedExpenseTemplateModel, tpl_id)
        assert tpl_row.category == "other"


def test_correct_category_updates_cache_user_correction(cli_db):
    """After correcting any source_type, the cache row has source=user_correction."""
    engine, _ = cli_db
    tx_id = None
    tx_description = "Farmacia Popular"

    with Session(engine) as session:
        iid = _ingestion_row(session)
        tx = _bank_tx(session, ingestion_id=iid, description=tx_description, category="other")
        tx_id = tx.id
        session.commit()

    _correct_transaction_category(
        _correct_args(source_type="bank_transaction", record_id=tx_id, new_category="health")
    )

    with Session(engine) as session:
        normalized = normalize_description(tx_description)
        cache = session.get(TransactionCategoryCacheModel, normalized)
        assert cache is not None
        assert cache.source.value == "user_correction"
        assert cache.category == "health"


def test_correct_category_invalid_record_id(cli_db):
    """A nonexistent bank_transaction record_id returns not_found."""
    result = _correct_transaction_category(
        _correct_args(source_type="bank_transaction", record_id=_new_id(), new_category="food")
    )
    assert not result.ok
    assert result.error.code == ResultCode.not_found


def test_correct_category_invalid_invoice_line_id(cli_db):
    """A nonexistent credit_card_invoice_line returns not_found."""
    result = _correct_transaction_category(
        _correct_args(
            source_type="credit_card_invoice_line",
            record_id=_new_id(),
            new_category="food",
        )
    )
    assert not result.ok
    assert result.error.code == ResultCode.not_found


def test_correct_category_invalid_entry_id(cli_db):
    """A nonexistent fixed_expense_entry returns not_found."""
    result = _correct_transaction_category(
        _correct_args(source_type="fixed_expense_entry", record_id=_new_id(), new_category="food")
    )
    assert not result.ok
    assert result.error.code == ResultCode.not_found
