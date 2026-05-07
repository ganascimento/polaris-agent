"""Integration tests for polaris.tools.forecasts handlers."""

from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from polaris.infra.db.enums import (
    CreditCardBrand,
    IngestionStatus,
)
from polaris.infra.db.models.bank_transaction import BankTransactionModel
from polaris.infra.db.models.credit_card import CreditCardModel
from polaris.infra.db.models.credit_card_purchase import CreditCardPurchaseModel
from polaris.infra.db.models.ingestion_log import IngestionLogModel
from polaris.tools._schemas.forecasts import (
    CompareMonthsInput,
    ForecastCardFreedInput,
    ForecastMonthCloseInput,
    GetActiveCommitmentsInput,
    GetPatternInsightsInput,
)
from polaris.tools.forecasts import (
    _compare_months,
    _forecast_card_freed,
    _forecast_month_close,
    _get_active_commitments,
    _get_pattern_insights,
)


def _new_id() -> str:
    return str(uuid4())


@pytest.fixture()
def populate_db(cli_db):
    engine, _ = cli_db
    with Session(engine) as session:
        ing = IngestionLogModel(
            id=_new_id(),
            uploaded_file_ref="x",
            llm_model="m",
            raw_llm_response="",
            validation_status=IngestionStatus.ok,
        )
        session.add(ing)
        session.flush()
        yield session, ing.id
        session.commit()


def test_forecast_month_close_returns_balance(populate_db) -> None:
    session, ing = populate_db
    session.add(
        BankTransactionModel(
            id=_new_id(),
            occurred_at=datetime(2026, 4, 5, tzinfo=UTC),
            value=Decimal("1000"),
            description="d",
            raw_description="r",
            category="other",
            ingestion_id=ing,
        )
    )
    session.commit()

    result = _forecast_month_close(ForecastMonthCloseInput(reference_date=date(2026, 4, 15)))
    d = result.to_dict()
    assert d["ok"] is True
    assert d["data"]["current_balance"] == "1000.00" or d["data"]["current_balance"] == "1000"
    assert "projected_balance_eom" in d["data"]


def test_forecast_card_freed_returns_by_month(populate_db) -> None:
    session, _ = populate_db
    cid = _new_id()
    session.add(CreditCardModel(id=cid, nickname="C", brand=CreditCardBrand.visa, active=True))
    session.flush()
    now_month = datetime.now(UTC).strftime("%Y-%m")
    session.add(
        CreditCardPurchaseModel(
            id=_new_id(),
            card_id=cid,
            description="P",
            purchase_date=date(2026, 1, 10),
            total_value=Decimal("3000"),
            monthly_value=Decimal("500"),
            installments_total=6,
            first_installment_month=now_month,
            last_installment_month=now_month,
        )
    )
    session.commit()

    result = _forecast_card_freed(ForecastCardFreedInput(horizon_months=3))
    d = result.to_dict()
    assert d["ok"] is True
    assert "by_month" in d["data"]
    assert d["data"]["horizon_months"] == 3


def test_forecast_card_freed_empty(populate_db) -> None:
    populate_db
    result = _forecast_card_freed(ForecastCardFreedInput(horizon_months=6))
    d = result.to_dict()
    assert d["ok"] is True
    assert d["data"]["total_freed"] in ("0", "0.00")


def test_get_active_commitments_empty(populate_db) -> None:
    populate_db
    result = _get_active_commitments(GetActiveCommitmentsInput())
    d = result.to_dict()
    assert d["ok"] is True
    assert d["data"]["commitments"] == []


def test_compare_months_simple(populate_db) -> None:
    session, ing = populate_db
    for m, v in [("2026-04", "-1000"), ("2026-03", "-800")]:
        y, mn = m.split("-")
        session.add(
            BankTransactionModel(
                id=_new_id(),
                occurred_at=datetime(int(y), int(mn), 15, tzinfo=UTC),
                value=Decimal(v),
                description="d",
                raw_description="r",
                category="food",
                ingestion_id=ing,
            )
        )
    session.commit()

    result = _compare_months(CompareMonthsInput(reference_months=["2026-04", "2026-03"]))
    d = result.to_dict()
    assert d["ok"] is True
    assert "2026-04" in d["data"]["months"]
    assert "2026-04_vs_2026-03" in d["data"]["deltas"]


def test_get_pattern_insights_empty(populate_db) -> None:
    populate_db
    result = _get_pattern_insights(GetPatternInsightsInput(reference_month="2026-04"))
    d = result.to_dict()
    assert d["ok"] is True
    assert d["data"]["insights"] == []
