class ExpensesDomainError(Exception):
    pass


class InvalidTemplateError(ExpensesDomainError):
    pass


class TemplateAlreadyDisabledError(ExpensesDomainError):
    def __init__(self, description: str):
        super().__init__(f"template {description!r} is already disabled")
        self.description = description


class TemplateAlreadyActiveError(ExpensesDomainError):
    def __init__(self, description: str):
        super().__init__(f"template {description!r} is already active")
        self.description = description


class InvalidBankTransactionError(ExpensesDomainError):
    pass


class InvalidFixedExpenseEntryError(ExpensesDomainError):
    pass


class EntryAlreadyPaidError(ExpensesDomainError):
    pass


class TransactionAlreadyAssignedError(ExpensesDomainError):
    def __init__(self, current_entry_id: str, attempted_entry_id: str):
        super().__init__(
            f"transaction already assigned to entry {current_entry_id}; "
            f"refusing to reassign to {attempted_entry_id}"
        )
        self.current_entry_id = current_entry_id
        self.attempted_entry_id = attempted_entry_id


class EntryNotFoundError(ExpensesDomainError):
    pass


class TemplateNotFoundError(ExpensesDomainError):
    pass


class AmbiguousEntryError(ExpensesDomainError):
    def __init__(self, candidates: list) -> None:
        self.candidates = candidates
        super().__init__(f"ambiguous: {len(candidates)} candidates match")


class AmbiguousTemplateError(ExpensesDomainError):
    def __init__(self, candidates: list) -> None:
        self.candidates = candidates
        super().__init__(f"ambiguous: {len(candidates)} templates match")
