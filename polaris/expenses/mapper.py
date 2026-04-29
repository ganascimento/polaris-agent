from polaris.db.mapper import Mapper
from polaris.db.models.bank_transaction import BankTransactionModel
from polaris.db.models.fixed_expense_entry import FixedExpenseEntryModel
from polaris.db.models.fixed_expense_template import FixedExpenseTemplateModel
from polaris.expenses.domain.bank_transaction import BankTransaction
from polaris.expenses.domain.fixed_expense_entry import FixedExpenseEntry
from polaris.expenses.domain.fixed_expense_template import FixedExpenseTemplate


class FixedExpenseTemplateMapper(Mapper[FixedExpenseTemplateModel, FixedExpenseTemplate]):
    model = FixedExpenseTemplateModel
    entity = FixedExpenseTemplate


class BankTransactionMapper(Mapper[BankTransactionModel, BankTransaction]):
    model = BankTransactionModel
    entity = BankTransaction


class FixedExpenseEntryMapper(Mapper[FixedExpenseEntryModel, FixedExpenseEntry]):
    model = FixedExpenseEntryModel
    entity = FixedExpenseEntry
