from polaris.cards.domain.invoice import Invoice, InvoiceLine
from polaris.db.mapper import Mapper
from polaris.db.models.credit_card_invoice import CreditCardInvoiceModel
from polaris.db.models.credit_card_invoice_line import CreditCardInvoiceLineModel


class InvoiceLineMapper(Mapper[CreditCardInvoiceLineModel, InvoiceLine]):
    model = CreditCardInvoiceLineModel
    entity = InvoiceLine


class InvoiceMapper(Mapper[CreditCardInvoiceModel, Invoice]):
    model = CreditCardInvoiceModel
    entity = Invoice
    relationships = {"lines": InvoiceLineMapper}
    ignore_columns = frozenset({"ingested_at"})
