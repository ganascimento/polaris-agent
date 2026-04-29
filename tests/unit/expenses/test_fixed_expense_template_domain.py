from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

import pytest

from polaris.db.enums import ExpenseKind, SubscriptionSubcategory
from polaris.expenses.domain.exceptions import (
    InvalidTemplateError,
    TemplateAlreadyActiveError,
    TemplateAlreadyDisabledError,
)
from polaris.expenses.domain.fixed_expense_template import FixedExpenseTemplate


def _make(**overrides) -> FixedExpenseTemplate:
    defaults = dict(
        id=None,
        description="Aluguel",
        category="other",
        due_day=10,
        default_value=Decimal("2500"),
        kind=ExpenseKind.recurring,
        subscription_subcategory=None,
        commitment_id=None,
        active=True,
        created_at=None,
        disabled_at=None,
        ingestion_id=None,
    )
    defaults.update(overrides)
    return FixedExpenseTemplate(**defaults)


# ── __post_init__ ────────────────────────────────────────────────────────


class TestPostInit:
    def test_rejects_empty_description(self):
        with pytest.raises(InvalidTemplateError, match="description"):
            _make(description="   ")

    def test_rejects_blank_description_string(self):
        with pytest.raises(InvalidTemplateError, match="description"):
            _make(description="")

    def test_strips_description_whitespace(self):
        t = _make(description="  Aluguel  ")
        assert t.description == "Aluguel"

    def test_rejects_due_day_zero(self):
        with pytest.raises(InvalidTemplateError, match="due_day"):
            _make(due_day=0)

    def test_rejects_due_day_above_31(self):
        with pytest.raises(InvalidTemplateError, match="due_day"):
            _make(due_day=32)

    def test_rejects_negative_due_day(self):
        with pytest.raises(InvalidTemplateError, match="due_day"):
            _make(due_day=-1)

    def test_rejects_zero_value(self):
        with pytest.raises(InvalidTemplateError, match="default_value"):
            _make(default_value=Decimal("0"))

    def test_rejects_negative_value(self):
        with pytest.raises(InvalidTemplateError, match="default_value"):
            _make(default_value=Decimal("-100"))

    def test_long_term_requires_commitment_id(self):
        with pytest.raises(InvalidTemplateError, match="commitment"):
            _make(kind=ExpenseKind.long_term, commitment_id=None)

    def test_long_term_with_commitment_passes(self):
        commitment = str(uuid4())
        t = _make(kind=ExpenseKind.long_term, commitment_id=commitment)
        assert t.kind is ExpenseKind.long_term
        assert t.commitment_id == commitment

    def test_subscription_subcategory_optional(self):
        t = _make(subscription_subcategory=SubscriptionSubcategory.streaming)
        assert t.subscription_subcategory is SubscriptionSubcategory.streaming


# ── disable ──────────────────────────────────────────────────────────────


class TestDisable:
    def test_marks_inactive_with_timestamp(self):
        t = _make()
        now = datetime.now(UTC)
        t.disable(now)
        assert t.active is False
        assert t.disabled_at == now

    def test_already_disabled_raises(self):
        t = _make(active=False, disabled_at=datetime.now(UTC))
        with pytest.raises(TemplateAlreadyDisabledError):
            t.disable(datetime.now(UTC))


# ── reactivate ───────────────────────────────────────────────────────────


class TestReactivate:
    def test_marks_active_clears_timestamp(self):
        t = _make(active=False, disabled_at=datetime.now(UTC))
        t.reactivate()
        assert t.active is True
        assert t.disabled_at is None

    def test_already_active_raises(self):
        t = _make(active=True)
        with pytest.raises(TemplateAlreadyActiveError):
            t.reactivate()


# ── update_default_value ─────────────────────────────────────────────────


class TestUpdateDefaultValue:
    def test_returns_true_on_change(self):
        t = _make(default_value=Decimal("2500"))
        assert t.update_default_value(Decimal("2700")) is True
        assert t.default_value == Decimal("2700")

    def test_returns_false_on_same(self):
        t = _make(default_value=Decimal("2500"))
        assert t.update_default_value(Decimal("2500")) is False
        assert t.default_value == Decimal("2500")


# ── purity smoke ─────────────────────────────────────────────────────────


def test_domain_module_does_not_import_sqlalchemy_directly():
    """Source-level guard: the dataclass module itself doesn't bind SQLAlchemy.

    Note: importing polaris.db.enums transitively loads polaris.db (which
    imports SQLAlchemy via its __init__.py), so a runtime sys.modules check
    is meaningless. We assert the source text instead — the domain file
    must not contain `import sqlalchemy`, `from sqlalchemy`, `pydantic`, or
    `langchain` references.
    """
    import polaris.expenses.domain.fixed_expense_template as mod

    src = open(mod.__file__).read()
    for forbidden in ("sqlalchemy", "pydantic", "langchain"):
        assert forbidden not in src.lower(), (
            f"domain module unexpectedly references {forbidden!r}"
        )
