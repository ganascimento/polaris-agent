"""Tests for `SnapshotService.materialize` and `DebateSessionRepository`.

Materialization queries existing repositories (forecasts, expenses,
cards, market). Tests seed `integration_db_session` with realistic
shapes and assert the resulting `Snapshot` reflects the seeded state.
Repository test covers create_with_snapshot + load round-trip.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import uuid4

from sqlalchemy.orm import Session

from polaris.db.enums import DebateStatus, IngestionStatus
from polaris.db.models.bank_transaction import BankTransactionModel
from polaris.db.models.credit_card import CreditCardModel
from polaris.db.models.credit_card_purchase import CreditCardPurchaseModel
from polaris.db.models.ingestion_log import IngestionLogModel
from polaris.db.models.market_rate import MarketRateModel
from polaris.debate.domain.snapshot import DecisionRequest
from polaris.debate.repository import DebateSessionRepository
from polaris.debate.service import SnapshotService

_TODAY = date(2026, 5, 15)


def _decision_request() -> DecisionRequest:
    return DecisionRequest(
        description="Notebook Dell XPS",
        total_value=Decimal("8000.00"),
        installments=12,
        installment_value=Decimal("666.67"),
        intended_date=_TODAY,
        user_intent="upgrade work machine",
    )


def _seed_minimal(session: Session) -> dict[str, str]:
    card_id = str(uuid4())
    ingestion_id = str(uuid4())
    session.add(
        IngestionLogModel(
            id=ingestion_id,
            uploaded_file_ref="seed.csv",
            llm_model="seed",
            raw_llm_response="{}",
            parsed_count=2,
            flagged_count=0,
            validation_status=IngestionStatus.ok,
        )
    )
    session.add(
        CreditCardModel(
            id=card_id,
            nickname="Nubank",
            last_four_digits="1234",
            brand="visa",
            closing_day=10,
            active=True,
        )
    )
    session.add(
        BankTransactionModel(
            id=str(uuid4()),
            occurred_at=datetime(2026, 5, 1, 9, 0, tzinfo=UTC),
            value=Decimal("8000.00"),
            description="payroll",
            raw_description="DEPOSITO SALARIO",
            category="income",
            ingestion_id=ingestion_id,
        )
    )
    session.add(
        BankTransactionModel(
            id=str(uuid4()),
            occurred_at=datetime(2026, 5, 5, 14, 0, tzinfo=UTC),
            value=Decimal("-2000.00"),
            description="rent",
            raw_description="ALUGUEL",
            category="housing",
            ingestion_id=ingestion_id,
        )
    )
    session.add(
        CreditCardPurchaseModel(
            id="p-active",
            card_id=card_id,
            description="iPhone",
            purchase_date=date(2025, 12, 5),
            total_value=Decimal("6000.00"),
            monthly_value=Decimal("500.00"),
            installments_total=12,
            first_installment_month="2026-01",
            last_installment_month="2026-12",
            category="other",
        )
    )
    session.add(
        CreditCardPurchaseModel(
            id="p-finished",
            card_id=card_id,
            description="Sofa",
            purchase_date=date(2025, 1, 1),
            total_value=Decimal("3000.00"),
            monthly_value=Decimal("250.00"),
            installments_total=12,
            first_installment_month="2025-01",
            last_installment_month="2025-12",
            category="other",
        )
    )
    now = datetime.now(UTC)
    for key, value, unit in [
        ("cdi_yearly", Decimal("11.50"), "%/year"),
        ("inflation_yearly", Decimal("4.50"), "%/year"),
        ("selic_yearly", Decimal("11.75"), "%/year"),
        ("user_benchmark_pct_of_cdi", Decimal("100.00"), "pct_of_cdi"),
    ]:
        session.merge(MarketRateModel(key=key, value=value, unit=unit, updated_at=now))
    session.commit()
    return {"card_id": card_id}


def test_materialize_returns_snapshot_with_eight_fields(integration_db_session: Session):
    _seed_minimal(integration_db_session)
    service = SnapshotService(integration_db_session)
    snapshot = service.materialize(
        telegram_user_id=42,
        decision_request=_decision_request(),
        today=_TODAY,
    )
    assert snapshot.decision_request.description == "Notebook Dell XPS"
    assert snapshot.cashflow_projection is not None
    assert snapshot.emergency_reserve is not None
    assert snapshot.spending_patterns is not None
    assert snapshot.credit_card_commitments is not None
    assert snapshot.market_assumptions is not None
    assert snapshot.data_quality is not None
    assert snapshot.user_supplied_context.entries == ()


def test_materialize_market_assumptions_populated_from_db(integration_db_session: Session):
    _seed_minimal(integration_db_session)
    service = SnapshotService(integration_db_session)
    snapshot = service.materialize(
        telegram_user_id=42,
        decision_request=_decision_request(),
        today=_TODAY,
    )
    keys = {r.key for r in snapshot.market_assumptions.rates}
    assert {"cdi_yearly", "inflation_yearly", "selic_yearly", "user_benchmark_pct_of_cdi"} <= keys


def test_materialize_credit_card_commitments_only_active(integration_db_session: Session):
    _seed_minimal(integration_db_session)
    service = SnapshotService(integration_db_session)
    snapshot = service.materialize(
        telegram_user_id=42,
        decision_request=_decision_request(),
        today=_TODAY,
    )
    purchase_ids = {p.purchase_id for p in snapshot.credit_card_commitments.active}
    assert "p-active" in purchase_ids
    assert "p-finished" not in purchase_ids


def test_materialize_credit_card_total_matches_active(integration_db_session: Session):
    _seed_minimal(integration_db_session)
    service = SnapshotService(integration_db_session)
    snapshot = service.materialize(
        telegram_user_id=42,
        decision_request=_decision_request(),
        today=_TODAY,
    )
    assert snapshot.credit_card_commitments.total_monthly == Decimal("500.00")


def test_materialize_empty_db_does_not_raise(integration_db_session: Session):
    integration_db_session.query(MarketRateModel).delete()
    integration_db_session.commit()
    service = SnapshotService(integration_db_session)
    snapshot = service.materialize(
        telegram_user_id=42,
        decision_request=_decision_request(),
        today=_TODAY,
    )
    assert snapshot.market_assumptions.rates == ()
    assert snapshot.credit_card_commitments.active == ()
    fields = {c.field for c in snapshot.data_quality.caveats}
    assert "market_assumptions" in fields
    assert "emergency_reserve" in fields


def test_materialize_empty_db_includes_short_history_caveat(integration_db_session: Session):
    service = SnapshotService(integration_db_session)
    snapshot = service.materialize(
        telegram_user_id=42,
        decision_request=_decision_request(),
        today=_TODAY,
    )
    fields = {c.field for c in snapshot.data_quality.caveats}
    assert "cashflow_projection" in fields


def test_repository_persists_and_loads_snapshot(integration_db_session: Session):
    _seed_minimal(integration_db_session)
    service = SnapshotService(integration_db_session)
    snapshot = service.materialize(
        telegram_user_id=42,
        decision_request=_decision_request(),
        today=_TODAY,
    )
    repo = DebateSessionRepository(integration_db_session)
    debate = repo.create_with_snapshot(telegram_user_id=42, snapshot=snapshot)
    integration_db_session.commit()
    assert debate.id
    assert debate.status is DebateStatus.running
    loaded = repo.load(debate.id)
    assert loaded is not None
    assert loaded.snapshot == snapshot


def test_repository_returns_entity_not_model(integration_db_session: Session):
    _seed_minimal(integration_db_session)
    service = SnapshotService(integration_db_session)
    snapshot = service.materialize(
        telegram_user_id=42,
        decision_request=_decision_request(),
        today=_TODAY,
    )
    repo = DebateSessionRepository(integration_db_session)
    debate = repo.create_with_snapshot(telegram_user_id=42, snapshot=snapshot)
    integration_db_session.commit()
    from polaris.debate.domain.debate_session import DebateSession

    assert isinstance(debate, DebateSession)
    loaded = repo.load(debate.id)
    assert isinstance(loaded, DebateSession)


def test_load_unknown_id_returns_none(integration_db_session: Session):
    repo = DebateSessionRepository(integration_db_session)
    assert repo.load(str(uuid4())) is None
