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

from polaris.debate.domain.snapshot import DecisionRequest
from polaris.debate.repository import DebateSessionRepository
from polaris.debate.service import SnapshotService
from polaris.infra.db.enums import DebateStatus, IngestionStatus
from polaris.infra.db.models.bank_transaction import BankTransactionModel
from polaris.infra.db.models.credit_card import CreditCardModel
from polaris.infra.db.models.credit_card_purchase import CreditCardPurchaseModel
from polaris.infra.db.models.fixed_expense_entry import FixedExpenseEntryModel
from polaris.infra.db.models.ingestion_log import IngestionLogModel
from polaris.infra.db.models.market_rate import MarketRateModel
from polaris.profile.repository import UserIncomeHistoryRepository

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


def test_materialize_returns_snapshot_with_expected_fields(integration_db_session: Session):
    _seed_minimal(integration_db_session)
    service = SnapshotService(integration_db_session)
    snapshot = service.materialize(
        telegram_user_id=42,
        decision_request=_decision_request(),
        today=_TODAY,
    )
    assert snapshot.decision_request.description == "Notebook Dell XPS"
    assert snapshot.cashflow_projection is not None
    assert snapshot.affordability_projection is not None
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


def test_materialize_cashflow_uses_fixed_expense_entries(integration_db_session: Session):
    _seed_minimal(integration_db_session)
    paid_at = datetime(2026, 5, 6, 10, 0, tzinfo=UTC)
    integration_db_session.add_all(
        [
            FixedExpenseEntryModel(
                id=str(uuid4()),
                template_id=None,
                reference_month="2026-05",
                description="Condominio",
                category="housing",
                due_date=date(2026, 5, 6),
                value=Decimal("688.00"),
                paid=True,
                paid_at=paid_at,
            ),
            FixedExpenseEntryModel(
                id=str(uuid4()),
                template_id=None,
                reference_month="2026-05",
                description="Cartao",
                category="card",
                due_date=date(2026, 5, 15),
                value=Decimal("8650.00"),
                paid=False,
                paid_at=None,
            ),
        ]
    )
    integration_db_session.commit()

    service = SnapshotService(integration_db_session)
    snapshot = service.materialize(
        telegram_user_id=42,
        decision_request=_decision_request(),
        today=date(2026, 5, 6),
    )

    may = snapshot.cashflow_projection.months[0]
    assert may.reference_month == "2026-05"
    assert may.inflows == Decimal("8000.00")
    assert may.fixed_outflows == Decimal("9338.00")
    assert may.projected_balance_end == Decimal("-2650.00")

    affordability = snapshot.affordability_projection.months[0]
    assert affordability.reference_month == "2026-05"
    assert affordability.expected_income == Decimal("8000.00")
    assert affordability.fixed_outflows_total == Decimal("9338.00")
    assert affordability.fixed_outflows_paid == Decimal("688.00")
    assert affordability.fixed_outflows_open == Decimal("8650.00")
    assert affordability.new_purchase_installment == Decimal("666.67")
    assert affordability.free_cashflow_after_purchase == Decimal("-2004.67")


def test_materialize_affordability_can_recommend_waiting_for_future_month(
    integration_db_session: Session,
):
    _seed_minimal(integration_db_session)
    ingestion_id = integration_db_session.query(IngestionLogModel.id).first()[0]
    integration_db_session.add(
        BankTransactionModel(
            id=str(uuid4()),
            occurred_at=datetime(2026, 5, 2, 9, 0, tzinfo=UTC),
            value=Decimal("22000.00"),
            description="extra income",
            raw_description="RENDA EXTRA",
            category="income",
            ingestion_id=ingestion_id,
        )
    )
    integration_db_session.add_all(
        [
            FixedExpenseEntryModel(
                id=str(uuid4()),
                template_id=None,
                reference_month="2026-05",
                description="Maio pesado",
                category="other",
                due_date=date(2026, 5, 20),
                value=Decimal("30828.43"),
                paid=False,
                paid_at=None,
            ),
            FixedExpenseEntryModel(
                id=str(uuid4()),
                template_id=None,
                reference_month="2026-06",
                description="Junho normal",
                category="other",
                due_date=date(2026, 6, 20),
                value=Decimal("15000.00"),
                paid=False,
                paid_at=None,
            ),
        ]
    )
    integration_db_session.commit()

    service = SnapshotService(integration_db_session)
    snapshot = service.materialize(
        telegram_user_id=42,
        decision_request=DecisionRequest(
            description="Notebook",
            total_value=Decimal("2700.00"),
            installments=18,
            installment_value=Decimal("150.00"),
            intended_date=date(2026, 5, 6),
            user_intent="work",
        ),
        today=date(2026, 5, 6),
    )

    may, june = snapshot.affordability_projection.months[:2]
    assert may.expected_income == Decimal("30000.00")
    assert may.free_cashflow_after_purchase == Decimal("-978.43")
    assert june.fixed_outflows_total == Decimal("15000.00")
    assert june.free_cashflow_after_purchase == Decimal("14850.00")
    assert snapshot.affordability_projection.first_affordable_month == "2026-06"


def test_materialize_affordability_prefers_profile_monthly_income(
    integration_db_session: Session,
):
    UserIncomeHistoryRepository(integration_db_session).add(
        telegram_user_id=42,
        monthly_income=Decimal("30000.00"),
        effective_date=date(2026, 5, 6),
        income_source="user_declared",
        now=datetime(2026, 5, 6, 12, 0, tzinfo=UTC),
    )
    integration_db_session.add(
        FixedExpenseEntryModel(
            id=str(uuid4()),
            template_id=None,
            reference_month="2026-05",
            description="Maio pesado",
            category="other",
            due_date=date(2026, 5, 20),
            value=Decimal("30828.43"),
            paid=False,
            paid_at=None,
        )
    )
    integration_db_session.commit()

    service = SnapshotService(integration_db_session)
    snapshot = service.materialize(
        telegram_user_id=42,
        decision_request=DecisionRequest(
            description="Notebook",
            total_value=Decimal("17100.00"),
            installments=18,
            installment_value=Decimal("950.00"),
            intended_date=date(2026, 5, 6),
            user_intent="work",
        ),
        today=date(2026, 5, 6),
    )

    affordability = snapshot.affordability_projection
    assert affordability.income_source == "declared:user_declared@2026-05-06"
    assert affordability.income_months_considered == 0
    assert affordability.months[0].expected_income == Decimal("30000.00")
    assert affordability.months[0].free_cashflow_after_purchase == Decimal("-1778.43")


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
