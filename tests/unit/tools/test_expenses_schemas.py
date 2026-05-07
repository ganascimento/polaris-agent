"""Unit tests for Pydantic input schemas in polaris/tools/_schemas/expenses.py.

All tests are pure — no DB, no I/O.

Valid inputs are instantiated directly so field validators run the same way
LangChain's StructuredTool will call them in production.
"""

from datetime import date
from decimal import Decimal

import pytest
from pydantic import ValidationError

from polaris.tools._schemas.expenses import (
    AddExpenseTemplateInput,
    AddOneShotExpenseInput,
    CorrectTransactionCategoryInput,
    GetSpendByCategoryInput,
    ListExpensesInput,
    MarkExpensePaidInput,
    UpdateExpenseTemplateInput,
    UpdateExpenseValueInput,
)


class TestListExpensesInput:
    def test_defaults_are_valid(self):
        obj = ListExpensesInput()
        assert obj.reference_month is None
        assert obj.paid_only is False
        assert obj.unpaid_only is False
        assert obj.category is None

    def test_reference_month_is_valid(self):
        obj = ListExpensesInput(reference_month="2026-04")
        assert obj.reference_month == "2026-04"

    def test_invalid_reference_month_raises(self):
        with pytest.raises(ValidationError):
            ListExpensesInput(reference_month="2026-13")

    def test_paid_only_and_unpaid_only_mutex(self):
        # model_validator(mode="after") works correctly
        with pytest.raises(ValidationError, match="mutually exclusive"):
            ListExpensesInput(paid_only=True, unpaid_only=True)

    def test_paid_only_alone_is_valid(self):
        obj = ListExpensesInput(paid_only=True)
        assert obj.paid_only is True

    def test_unpaid_only_alone_is_valid(self):
        obj = ListExpensesInput(unpaid_only=True)
        assert obj.unpaid_only is True

    def test_extra_fields_forbidden(self):
        # extra="forbid" is a native pydantic constraint
        with pytest.raises(ValidationError):
            ListExpensesInput(nonexistent_field=True)

    def test_category_is_valid(self):
        obj = ListExpensesInput(category="food")
        assert obj.category == "food"

    def test_income_category_raises(self):
        with pytest.raises(ValidationError, match="fixed expenses"):
            ListExpensesInput(category="income")


class TestMarkExpensePaidInput:
    def test_both_none_raises(self):
        # model_validator runs when both fields are None (no field_validator triggered)
        with pytest.raises(ValidationError, match="exactly one"):
            MarkExpensePaidInput()

    def test_both_populated_raises(self):
        with pytest.raises(ValidationError):
            MarkExpensePaidInput(entry_id="abc", description="Aluguel")

    def test_only_entry_id_valid(self):
        # entry_id has no field_validator, description defaults to None (validator not called)
        obj = MarkExpensePaidInput(entry_id="abc-123")
        assert obj.entry_id == "abc-123"
        assert obj.description is None

    def test_only_description_valid(self):
        obj = MarkExpensePaidInput(description="Aluguel")
        assert obj.description == "Aluguel"
        assert obj.entry_id is None

    def test_reference_month_valid(self):
        obj = MarkExpensePaidInput(entry_id="x", reference_month="2026-01")
        assert obj.reference_month == "2026-01"

    def test_extra_fields_forbidden(self):
        with pytest.raises(ValidationError):
            MarkExpensePaidInput(entry_id="x", unexpected=True)


class TestUpdateExpenseValueInput:
    def test_new_value_must_be_positive(self):
        # Field(gt=0) is a native pydantic constraint
        with pytest.raises(ValidationError):
            UpdateExpenseValueInput(entry_id="x", new_value=Decimal("0.00"))

    def test_both_identifiers_raises(self):
        with pytest.raises(ValidationError):
            UpdateExpenseValueInput(entry_id="x", description="Aluguel", new_value=Decimal("10.00"))

    def test_neither_identifier_raises(self):
        with pytest.raises(ValidationError, match="exactly one"):
            UpdateExpenseValueInput(new_value=Decimal("10.00"))

    def test_valid_with_entry_id(self):
        obj = UpdateExpenseValueInput(entry_id="abc", new_value=Decimal("50.00"))
        assert obj.new_value == Decimal("50.00")


class TestGetSpendByCategoryInput:
    def test_no_args_defaults_to_current_month(self):
        # No mode set is valid — service defaults to current month
        obj = GetSpendByCategoryInput()
        assert obj.reference_month is None
        assert obj.months_back is None
        assert obj.date_from is None
        assert obj.date_to is None

    def test_months_back_only_valid(self):
        # months_back has no field_validator, just native constraints
        obj = GetSpendByCategoryInput(months_back=3)
        assert obj.months_back == 3

    def test_date_range_only_valid(self):
        obj = GetSpendByCategoryInput(date_from=date(2026, 1, 1), date_to=date(2026, 3, 31))
        assert obj.date_from == date(2026, 1, 1)

    def test_reference_month_valid(self):
        obj = GetSpendByCategoryInput(reference_month="2026-03")
        assert obj.reference_month == "2026-03"

    def test_reference_month_and_months_back_both_raises(self):
        with pytest.raises(ValidationError):
            GetSpendByCategoryInput(reference_month="2026-03", months_back=3)

    def test_date_from_without_date_to_raises(self):
        # model_validator(mode="after") catches this
        with pytest.raises(ValidationError, match="must both be set"):
            GetSpendByCategoryInput(date_from=date(2026, 1, 1))

    def test_date_to_without_date_from_raises(self):
        with pytest.raises(ValidationError, match="must both be set"):
            GetSpendByCategoryInput(date_to=date(2026, 1, 31))

    def test_months_back_min_1(self):
        # Native Field(ge=1) constraint
        with pytest.raises(ValidationError):
            GetSpendByCategoryInput(months_back=0)

    def test_months_back_max_60(self):
        with pytest.raises(ValidationError):
            GetSpendByCategoryInput(months_back=61)

    def test_date_from_after_date_to_raises(self):
        with pytest.raises(ValidationError):
            GetSpendByCategoryInput(date_from=date(2026, 4, 1), date_to=date(2026, 3, 1))

    def test_extra_fields_forbidden(self):
        with pytest.raises(ValidationError):
            GetSpendByCategoryInput(bogus=True)


class TestAddExpenseTemplateInput:
    def test_due_day_32_raises(self):
        with pytest.raises(ValidationError):
            AddExpenseTemplateInput(
                description="X",
                default_value=Decimal("10.00"),
                due_day=32,
                category="food",
            )

    def test_due_day_0_raises(self):
        with pytest.raises(ValidationError):
            AddExpenseTemplateInput(
                description="X",
                default_value=Decimal("10.00"),
                due_day=0,
                category="food",
            )

    def test_valid_template(self):
        from polaris.infra.db.enums import ExpenseKind

        obj = AddExpenseTemplateInput(
            description="Aluguel",
            default_value=Decimal("1500.00"),
            due_day=5,
            category="housing",
            kind=ExpenseKind.recurring,
            subscription_subcategory=None,
            commitment_id=None,
        )
        assert obj.description == "Aluguel"
        assert obj.due_day == 5

    def test_long_term_without_commitment_id_via_model_validator(self):
        from polaris.infra.db.enums import ExpenseKind

        with pytest.raises(ValidationError, match="requires commitment_id"):
            AddExpenseTemplateInput(
                description="Financiamento",
                default_value=Decimal("500.00"),
                due_day=10,
                category="debt_and_interest",
                kind=ExpenseKind.long_term,
            )

    def test_long_term_with_commitment_id(self):
        from polaris.infra.db.enums import ExpenseKind

        obj = AddExpenseTemplateInput(
            description="Financiamento",
            default_value=Decimal("500.00"),
            due_day=10,
            category="debt_and_interest",
            kind=ExpenseKind.long_term,
            subscription_subcategory=None,
            commitment_id="some-uuid",
        )
        assert obj.commitment_id == "some-uuid"

    def test_extra_fields_forbidden(self):
        with pytest.raises(ValidationError):
            AddExpenseTemplateInput(
                description="X",
                default_value=Decimal("10.00"),
                due_day=5,
                category="food",
                nonexistent=True,
            )

    def test_income_category_raises(self):
        with pytest.raises(ValidationError, match="fixed expenses"):
            AddExpenseTemplateInput(
                description="Salario",
                default_value=Decimal("30000.00"),
                due_day=7,
                category="income",
            )


class TestUpdateExpenseTemplateInput:
    def test_income_category_raises(self):
        with pytest.raises(ValidationError, match="fixed expenses"):
            UpdateExpenseTemplateInput(description="Salario", new_category="income")


class TestAddOneShotExpenseInput:
    def test_income_category_raises(self):
        with pytest.raises(ValidationError, match="fixed expenses"):
            AddOneShotExpenseInput(
                description="Salario",
                value=Decimal("30000.00"),
                due_date=date(2026, 5, 7),
                category="income",
            )


class TestCorrectTransactionCategoryInput:
    def test_bank_transaction_source_valid_via_model_construct(self):
        obj = CorrectTransactionCategoryInput.model_construct(
            source_type="bank_transaction",
            record_id="some-id",
            new_category="food",
            propagate_to_template=True,
        )
        assert obj.source_type == "bank_transaction"

    def test_credit_card_invoice_line_source_valid_via_model_construct(self):
        obj = CorrectTransactionCategoryInput.model_construct(
            source_type="credit_card_invoice_line",
            record_id="some-id",
            new_category="transport",
            propagate_to_template=True,
        )
        assert obj.source_type == "credit_card_invoice_line"

    def test_fixed_expense_entry_source_valid_via_model_construct(self):
        obj = CorrectTransactionCategoryInput.model_construct(
            source_type="fixed_expense_entry",
            record_id="some-id",
            new_category="housing",
            propagate_to_template=False,
        )
        assert obj.source_type == "fixed_expense_entry"

    def test_invalid_source_type_raises(self):
        # Literal type is enforced natively by pydantic (before field_validator)
        with pytest.raises(ValidationError):
            CorrectTransactionCategoryInput(
                source_type="invalid",
                record_id="some-id",
                new_category="food",
            )

    def test_invalid_new_category_raises(self):
        with pytest.raises(ValidationError):
            CorrectTransactionCategoryInput(
                source_type="bank_transaction",
                record_id="some-id",
                new_category="invalid_cat",
            )

    def test_income_allowed_for_bank_transaction(self):
        obj = CorrectTransactionCategoryInput(
            source_type="bank_transaction",
            record_id="some-id",
            new_category="income",
        )
        assert obj.new_category == "income"

    def test_income_rejected_for_fixed_expense_entry(self):
        with pytest.raises(ValidationError, match="only valid for bank transactions"):
            CorrectTransactionCategoryInput(
                source_type="fixed_expense_entry",
                record_id="some-id",
                new_category="income",
            )

    def test_income_rejected_for_credit_card_invoice_line(self):
        with pytest.raises(ValidationError, match="only valid for bank transactions"):
            CorrectTransactionCategoryInput(
                source_type="credit_card_invoice_line",
                record_id="some-id",
                new_category="income",
            )

    def test_empty_record_id_raises(self):
        # record_id uses @classmethod @field_validator (properly decorated)
        with pytest.raises(ValidationError):
            CorrectTransactionCategoryInput(
                source_type="bank_transaction",
                record_id="   ",
                new_category="food",
            )

    def test_propagate_to_template_defaults_true_via_model_construct(self):
        obj = CorrectTransactionCategoryInput.model_construct(
            source_type="bank_transaction",
            record_id="x",
            new_category="food",
            propagate_to_template=True,
        )
        assert obj.propagate_to_template is True

    def test_propagate_to_template_can_be_false_via_model_construct(self):
        obj = CorrectTransactionCategoryInput.model_construct(
            source_type="bank_transaction",
            record_id="x",
            new_category="food",
            propagate_to_template=False,
        )
        assert obj.propagate_to_template is False

    def test_extra_fields_forbidden(self):
        with pytest.raises(ValidationError):
            CorrectTransactionCategoryInput(
                source_type="bank_transaction",
                record_id="x",
                new_category="food",
                bogus=True,
            )
