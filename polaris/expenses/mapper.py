from polaris.expenses.domain.bank_transaction import BankTransaction
from polaris.expenses.domain.fixed_expense_entry import FixedExpenseEntry
from polaris.expenses.domain.fixed_expense_template import FixedExpenseTemplate
from polaris.infra.db.mapper import Mapper
from polaris.infra.db.models.bank_transaction import BankTransactionModel
from polaris.infra.db.models.fixed_expense_entry import FixedExpenseEntryModel
from polaris.infra.db.models.fixed_expense_template import FixedExpenseTemplateModel


class FixedExpenseTemplateMapper(Mapper[FixedExpenseTemplateModel, FixedExpenseTemplate]):
    model = FixedExpenseTemplateModel
    entity = FixedExpenseTemplate


class BankTransactionMapper(Mapper[BankTransactionModel, BankTransaction]):
    model = BankTransactionModel
    entity = BankTransaction


class FixedExpenseEntryMapper(Mapper[FixedExpenseEntryModel, FixedExpenseEntry]):
    model = FixedExpenseEntryModel
    entity = FixedExpenseEntry
