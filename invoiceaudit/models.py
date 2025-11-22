from datetime import date
from decimal import Decimal
from enum import Enum
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, computed_field, model_validator


Identifier = Annotated[str, Field(min_length=1, max_length=100)]
Quantity = Annotated[Decimal, Field(gt=0, max_digits=16, decimal_places=4)]
Price = Annotated[Decimal, Field(ge=0, max_digits=16, decimal_places=4)]
Money = Annotated[Decimal, Field(ge=0, max_digits=16, decimal_places=2)]
Currency = Literal["USD", "EUR", "GBP"]


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class DocumentType(str, Enum):
    purchase_order = "purchase_order"
    receipt = "receipt"
    invoice = "invoice"


class OrderLine(Record):
    sku: Identifier
    description: str
    quantity: Quantity
    unit_price: Price


class InvoiceLine(OrderLine):
    line_total: Money


class ReceiptLine(Record):
    sku: Identifier
    description: str
    quantity: Quantity


class PurchaseOrder(Record):
    kind: Literal["purchase_order"]
    number: Identifier
    vendor_id: Identifier
    vendor_name: Identifier
    issued_on: date
    currency: Currency
    payment_days: Annotated[int, Field(ge=0, le=365)]
    lines: Annotated[list[OrderLine], Field(min_length=1)]

    @model_validator(mode="after")
    def unique_skus(self):
        if len({line.sku.casefold() for line in self.lines}) != len(self.lines):
            raise ValueError("purchase order SKU must be unique")
        return self


class Receipt(Record):
    kind: Literal["receipt"]
    number: Identifier
    po_number: Identifier
    vendor_id: Identifier
    received_on: date
    lines: Annotated[list[ReceiptLine], Field(min_length=1)]


class Invoice(Record):
    kind: Literal["invoice"]
    number: Identifier
    po_number: Identifier
    vendor_id: Identifier
    vendor_name: Identifier
    issued_on: date
    due_on: date
    currency: Currency
    lines: Annotated[list[InvoiceLine], Field(min_length=1)]
    subtotal: Money
    tax_rate: Annotated[Decimal, Field(ge=0, le=100, decimal_places=4)]
    tax: Money
    total: Money


Document = Annotated[
    PurchaseOrder | Receipt | Invoice,
    Field(discriminator="kind"),
]


class SourcedDocument(Record):
    document: Document
    source: str
    sha256: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
    extraction: Literal["json", "multimodal"]


class Finding(Record):
    code: str
    severity: Literal["block", "review"]
    message: str
    sources: list[str]
    expected: str | None = None
    observed: str | None = None


class InvoiceResult(Record):
    source: str
    vendor: str
    number: str
    currency: Currency
    total: Money
    findings: list[Finding]

    @computed_field
    @property
    def status(self) -> str:
        if any(finding.severity == "block" for finding in self.findings):
            return "hold"
        if self.findings:
            return "review"
        return "clear"


class IntakeError(Record):
    source: str
    message: str


class AuditReport(Record):
    invoices: list[InvoiceResult]
    input_errors: list[IntakeError] = Field(default_factory=list)
