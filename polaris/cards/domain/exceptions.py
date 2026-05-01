class CardsDomainError(Exception):
    pass


class InvoiceAlreadyClosedError(CardsDomainError):
    def __init__(self, invoice_id: str):
        super().__init__(f"invoice {invoice_id} is already closed")
        self.invoice_id = invoice_id


class InvoiceNotReadyToCloseError(CardsDomainError):
    def __init__(self, invoice_id: str, closing_date_iso: str, today_iso: str):
        super().__init__(
            f"invoice {invoice_id} cannot close yet: "
            f"closing_date={closing_date_iso}, today={today_iso}"
        )
        self.invoice_id = invoice_id


class InvalidCreditCardError(CardsDomainError):
    pass


class InvalidPurchaseError(CardsDomainError):
    pass


class CardClosingDayAlreadySetError(CardsDomainError):
    def __init__(self, current: int, attempted: int):
        super().__init__(f"closing_day already {current}; refusing to overwrite with {attempted}")
        self.current = current
        self.attempted = attempted


class CardNotFoundError(CardsDomainError):
    pass


class AmbiguousCardError(CardsDomainError):
    def __init__(self, candidates: list) -> None:
        self.candidates = candidates
        super().__init__(f"ambiguous: {len(candidates)} cards match")


class CardAlreadyDisabledError(CardsDomainError):
    pass


class PurchaseNotFoundError(CardsDomainError):
    pass


class AmbiguousPurchaseError(CardsDomainError):
    def __init__(self, candidates: list) -> None:
        self.candidates = candidates
        super().__init__(f"ambiguous: {len(candidates)} purchases match")


class InvoiceNotFoundError(CardsDomainError):
    pass
