from datetime import UTC, date, datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from polaris.cards.repository import (
    CreditCardPurchaseRepository,
    InvoiceRepository,
)
from polaris.expenses.repository import (
    BankTransactionRepository,
    FixedExpenseEntryRepository,
    FixedExpenseTemplateRepository,
)
from polaris.forecasts._helpers import (
    iter_months,
    last_day_of_month,
)
from polaris.forecasts.domain.services.card_freed import (
    CardFreedForecast,
    build_card_freed_forecast,
)
from polaris.forecasts.domain.services.compare import (
    CompareReport,
    MonthSummary,
    compare_months,
)
from polaris.forecasts.domain.services.month_close import (
    MonthCloseForecast,
    build_month_close_forecast,
)
from polaris.forecasts.domain.services.patterns import Insight, detect_patterns
from polaris.infra.db.models.long_term_commitment import LongTermCommitmentModel


class ForecastsService:
    def __init__(self, session: Session) -> None:
        self._session = session
        self._bank = BankTransactionRepository(session)
        self._entries = FixedExpenseEntryRepository(session)
        self._templates = FixedExpenseTemplateRepository(session)
        self._invoices = InvoiceRepository(session)
        self._purchases = CreditCardPurchaseRepository(session)

    def forecast_month_close(self, *, reference_date: date | None = None) -> MonthCloseForecast:
        ref = reference_date or datetime.now(UTC).date()
        reference_month = ref.strftime("%Y-%m")
        eom = last_day_of_month(reference_month)
        balance = self._bank.total_balance_until(ref)
        open_entries = self._entries.find_unpaid_in_month(reference_month, due_from=ref, due_to=eom)
        draft_invoices = self._invoices.list_drafts_due_between(ref, eom)
        return build_month_close_forecast(
            reference_date=ref,
            reference_month=reference_month,
            bank_transaction_balance_until=balance,
            open_entries_due_in_remaining_month=open_entries,
            draft_invoice_payments_in_remaining_month=draft_invoices,
        )

    def forecast_card_freed(self, *, horizon_months: int = 6) -> CardFreedForecast:
        today = datetime.now(UTC).date()
        current_month = today.strftime("%Y-%m")
        active = self._purchases.list_active(card_id=None, current_month=current_month)
        return build_card_freed_forecast(
            active_purchases=active,
            current_month=current_month,
            horizon_months=horizon_months,
        )

    def list_active_commitments(self, *, today: date) -> list[dict]:
        templates = self._templates.list_with_commitments(active_only=True)
        result: list[dict] = []
        commitment_ids = [t.commitment_id for t in templates if t.commitment_id]
        if not commitment_ids:
            return []
        rows = self._session.scalars(
            select(LongTermCommitmentModel).where(LongTermCommitmentModel.id.in_(commitment_ids))
        ).all()
        commitments_by_id = {row.id: row for row in rows}

        for tpl in templates:
            commitment = commitments_by_id.get(tpl.commitment_id)
            if commitment is None:
                continue
            remaining = self._compute_remaining_installments(commitment, today)
            result.append(
                {
                    "commitment_id": commitment.id,
                    "description": commitment.description,
                    "category": commitment.category.value,
                    "monthly_value": str(commitment.monthly_value),
                    "total_value": (
                        str(commitment.total_value) if commitment.total_value else None
                    ),
                    "total_installments": commitment.total_installments,
                    "remaining_installments": remaining,
                    "start_date": commitment.start_date.isoformat(),
                    "end_date": (commitment.end_date.isoformat() if commitment.end_date else None),
                    "template_id": tpl.id,
                    "template_active": tpl.active,
                    "template_description": tpl.description,
                }
            )
        return result

    @staticmethod
    def _compute_remaining_installments(commitment, today: date) -> int | None:
        if commitment.total_installments is None:
            return None
        if commitment.end_date is None:
            return commitment.total_installments
        if today >= commitment.end_date:
            return 0
        # Months from today to end_date inclusive
        cur = date(today.year, today.month, 1)
        end = date(commitment.end_date.year, commitment.end_date.month, 1)
        months = (end.year - cur.year) * 12 + (end.month - cur.month) + 1
        return max(0, min(commitment.total_installments, months))

    def compare_months_report(self, *, reference_months: list[str]) -> CompareReport:
        agg = self._bank.aggregate_outflows_by_month_and_category(reference_months)
        summaries: list[MonthSummary] = []
        for m in reference_months:
            by_cat = agg.get(m, {})
            total = sum(by_cat.values(), Decimal("0"))
            summaries.append(
                MonthSummary(reference_month=m, total_outflows=total, by_category=by_cat)
            )
        return compare_months(summaries=summaries)

    def detect_patterns_report(self, *, reference_month: str | None = None) -> list[Insight]:
        today = datetime.now(UTC).date()
        current = reference_month or today.strftime("%Y-%m")
        months = list(iter_months(current, 4, direction="backward"))
        agg = self._bank.aggregate_outflows_by_month_and_category(months)
        current_by_cat = agg.get(current, {})
        prev3_by_cat: dict[str, list[Decimal]] = {}
        for prev_m in months[1:]:
            for cat, val in agg.get(prev_m, {}).items():
                prev3_by_cat.setdefault(cat, []).append(val)
        after_day20 = self._bank.outflows_after_day_in_month(current, day=20)
        total_outflows = sum(current_by_cat.values(), Decimal("0"))
        return detect_patterns(
            current_month=current,
            current_spend_by_category=current_by_cat,
            prev3_spend_by_category=prev3_by_cat,
            current_spend_after_day20=after_day20,
            current_total_outflows=total_outflows,
        )
