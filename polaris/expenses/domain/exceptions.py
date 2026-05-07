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


class EntryNotMaterializedError(EntryNotFoundError):
    """Template exists but no entry was materialised for the given month yet."""

    def __init__(self, description: str, reference_month: str) -> None:
        super().__init__(
            f"template {description!r} exists but no entry has been materialised "
            f"for {reference_month}"
        )
        self.description = description
        self.reference_month = reference_month


class NoMatchingTemplateError(EntryNotFoundError):
    """No active template matches the given description."""

    def __init__(self, description: str) -> None:
        super().__init__(f"no active fixed expense template matches {description!r}")
        self.description = description


class TemplateNotFoundError(ExpensesDomainError):
    pass


class EntryHasTemplateError(ExpensesDomainError):
    """Cannot hard-delete a materialised entry that originated from a template.
    The proper action is to disable the template (so future months won't be
    materialised) or to mark the entry as unpaid — never silent deletion."""

    def __init__(self, entry_id: str, template_id: str) -> None:
        super().__init__(
            f"entry {entry_id!r} is bound to template {template_id!r}; "
            f"disable the template instead of deleting the entry"
        )
        self.entry_id = entry_id
        self.template_id = template_id


class AmbiguousEntryError(ExpensesDomainError):
    def __init__(self, candidates: list) -> None:
        self.candidates = candidates
        super().__init__(f"ambiguous: {len(candidates)} candidates match")


class AmbiguousTemplateError(ExpensesDomainError):
    def __init__(self, candidates: list) -> None:
        self.candidates = candidates
        super().__init__(f"ambiguous: {len(candidates)} templates match")
