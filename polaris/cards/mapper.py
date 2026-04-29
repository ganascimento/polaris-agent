from polaris.cards.domain.credit_card import CreditCard
from polaris.cards.domain.credit_card_purchase import CreditCardPurchase
from polaris.cards.domain.invoice import Invoice, InvoiceLine
from polaris.db.mapper import Mapper
from polaris.db.models.credit_card import CreditCardModel
from polaris.db.models.credit_card_invoice import CreditCardInvoiceModel
from polaris.db.models.credit_card_invoice_line import CreditCardInvoiceLineModel
from polaris.db.models.credit_card_purchase import CreditCardPurchaseModel


class InvoiceLineMapper(Mapper[CreditCardInvoiceLineModel, InvoiceLine]):
    model = CreditCardInvoiceLineModel
    entity = InvoiceLine


class InvoiceMapper(Mapper[CreditCardInvoiceModel, Invoice]):
    model = CreditCardInvoiceModel
    entity = Invoice
    relationships = {"lines": InvoiceLineMapper}
    ignore_columns = frozenset({"ingested_at"})


class CreditCardMapper(Mapper[CreditCardModel, CreditCard]):
    model = CreditCardModel
    entity = CreditCard


class CreditCardPurchaseMapper(Mapper[CreditCardPurchaseModel, CreditCardPurchase]):
    model = CreditCardPurchaseModel
    entity = CreditCardPurchase
