"""Reconcile a batch against purchase orders and received quantities."""

from collections import defaultdict
from datetime import timedelta
from decimal import Decimal, ROUND_HALF_UP

from invoiceaudit.models import (
    AuditReport,
    Finding,
    Invoice,
    InvoiceResult,
    PurchaseOrder,
    Receipt,
    SourcedDocument,
)

CENT = Decimal("0.01")
ZERO = Decimal(0)


def money(amount: Decimal) -> Decimal:
    return amount.quantize(CENT, rounding=ROUND_HALF_UP)


def normalized(value: str) -> str:
    return value.casefold().strip()


def fingerprint(invoice: Invoice) -> tuple:
    lines = tuple(sorted(
        (normalized(line.sku), line.quantity, line.unit_price, line.line_total)
        for line in invoice.lines
    ))
    return (
        normalized(invoice.vendor_id),
        normalized(invoice.po_number),
        invoice.issued_on,
        invoice.currency,
        lines,
        invoice.total,
    )


def reconcile(documents: list[SourcedDocument]) -> AuditReport:
    orders = defaultdict(list)
    receipts = defaultdict(list)
    invoices = []
    for item in documents:
        document = item.document
        if isinstance(document, PurchaseOrder):
            orders[normalized(document.number)].append(item)
        elif isinstance(document, Receipt):
            receipts[normalized(document.po_number)].append(item)
        else:
            invoices.append(item)

    invoices.sort(key=lambda item: item.document.issued_on)
    invoice_numbers = {}
    invoice_fingerprints = {}
    invoice_hashes = {}
    billed = defaultdict(Decimal)
    billing_sources = defaultdict(list)
    results = []

    for item in invoices:
        invoice = item.document
        findings = []

        def add(code, message, sources=(), expected=None, observed=None, severity="block"):
            findings.append(Finding(
                code=code,
                severity=severity,
                message=message,
                sources=[item.source, *sources],
                expected=str(expected) if expected is not None else None,
                observed=str(observed) if observed is not None else None,
            ))

        number_key = (normalized(invoice.vendor_id), normalized(invoice.number))
        fingerprint_key = fingerprint(invoice)
        duplicate = (
            invoice_numbers.get(number_key)
            or invoice_hashes.get(item.sha256)
        )
        possible_duplicate = invoice_fingerprints.get(fingerprint_key)
        if duplicate:
            add("duplicate_invoice", "Invoice number or document content already present.", [duplicate])
        elif possible_duplicate:
            add(
                "possible_duplicate",
                "Another invoice has identical invoice date, purchase order and line amounts.",
                [possible_duplicate],
                severity="review",
            )
        invoice_numbers.setdefault(number_key, item.source)
        invoice_hashes.setdefault(item.sha256, item.source)
        invoice_fingerprints.setdefault(fingerprint_key, item.source)

        calculated_subtotal = ZERO
        for line in invoice.lines:
            expected = money(line.quantity * line.unit_price)
            calculated_subtotal += expected
            if line.line_total != expected:
                add("line_total", f"Incorrect line total for {line.sku}.", expected=expected, observed=line.line_total)

        expected_tax = money(calculated_subtotal * invoice.tax_rate / 100)
        expected_total = calculated_subtotal + expected_tax
        for code, expected, actual in (
            ("subtotal", calculated_subtotal, invoice.subtotal),
            ("tax", expected_tax, invoice.tax),
            ("total", expected_total, invoice.total),
        ):
            if expected != actual:
                add(code, f"Reported {code} does not match calculated amount.", expected=expected, observed=actual)

        po_key = normalized(invoice.po_number)
        matching_orders = orders.get(po_key, [])
        if len(matching_orders) != 1:
            if not matching_orders:
                add("missing_po", f"Purchase order {invoice.po_number} not found.")
            else:
                add("ambiguous_po", f"More than one purchase order has number {invoice.po_number}.",
                    [order.source for order in matching_orders])
        else:
            po_item = matching_orders[0]
            po = po_item.document
            order_precedes_invoice = po.issued_on <= invoice.issued_on
            if not order_precedes_invoice:
                add("po_date", "Purchase order was issued after the invoice.",
                    [po_item.source], po.issued_on, invoice.issued_on)
            vendor_matches = normalized(po.vendor_id) == normalized(invoice.vendor_id)
            if not vendor_matches:
                add("vendor_mismatch", "Invoice and purchase order vendor identifiers differ.",
                    [po_item.source], po.vendor_id, invoice.vendor_id)
            elif normalized(po.vendor_name) != normalized(invoice.vendor_name):
                add("vendor_name", "Vendor names differ despite matching identifiers.",
                    [po_item.source], po.vendor_name, invoice.vendor_name, "review")

            currency_matches = po.currency == invoice.currency
            if not currency_matches:
                add("currency_mismatch", "Invoice and purchase order use different currencies.",
                    [po_item.source], po.currency, invoice.currency)

            try:
                due_date = invoice.issued_on + timedelta(days=po.payment_days)
            except OverflowError:
                due_date = None
                add("payment_terms", "Approved payment terms exceed the supported date range.",
                    [po_item.source], observed=invoice.due_on)
            if due_date is not None and invoice.due_on != due_date:
                add("payment_terms", "Invoice due date differs from approved payment terms.",
                    [po_item.source], due_date, invoice.due_on)

            received = defaultdict(Decimal)
            receipt_sources = defaultdict(list)
            receipt_keys = {}
            for receipt_item in receipts.get(po_key, []):
                receipt = receipt_item.document
                if normalized(receipt.vendor_id) != normalized(po.vendor_id):
                    add("receipt_vendor", "Receipt belongs to a different vendor.",
                        [po_item.source, receipt_item.source], po.vendor_id, receipt.vendor_id)
                    continue
                if receipt.received_on > invoice.issued_on:
                    continue
                if receipt.received_on < po.issued_on:
                    add("receipt_date", "Receipt predates the purchase order.",
                        [po_item.source, receipt_item.source], po.issued_on, receipt.received_on)
                    continue
                receipt_key = normalized(receipt.number)
                if receipt_key in receipt_keys:
                    add("duplicate_receipt", "Repeated goods receipt excluded from quantity totals.",
                        [receipt_keys[receipt_key], receipt_item.source], severity="review")
                    continue
                receipt_keys[receipt_key] = receipt_item.source
                for line in receipt.lines:
                    sku = normalized(line.sku)
                    received[sku] += line.quantity
                    if receipt_item.source not in receipt_sources[sku]:
                        receipt_sources[sku].append(receipt_item.source)

            order_lines = {normalized(line.sku): line for line in po.lines}
            invoice_quantities = defaultdict(Decimal)
            for line in invoice.lines:
                sku = normalized(line.sku)
                invoice_quantities[sku] += line.quantity
                if sku not in order_lines:
                    add("unknown_sku", f"{line.sku} is absent from the purchase order.", [po_item.source])
                elif currency_matches:
                    ordered_line = order_lines[sku]
                    if line.unit_price != ordered_line.unit_price:
                        add("unit_price", f"Unit price differs for {line.sku}.", [po_item.source],
                            ordered_line.unit_price, line.unit_price)

            for sku, quantity in invoice_quantities.items():
                if sku not in order_lines or duplicate:
                    continue
                key = (po_key, sku)
                cumulative = billed[key] + quantity
                if cumulative > order_lines[sku].quantity:
                    add("excess_order_quantity", f"Cumulative invoiced quantity exceeds PO quantity for {sku}.",
                        [po_item.source, *billing_sources[key]], order_lines[sku].quantity, cumulative)
                if cumulative > received[sku]:
                    add("unreceived_quantity", f"Cumulative invoiced quantity exceeds receipts for {sku}.",
                        [po_item.source, *receipt_sources[sku], *billing_sources[key]], received[sku], cumulative)
                if vendor_matches and currency_matches and order_precedes_invoice:
                    billed[key] += quantity
                    billing_sources[key].append(item.source)

        results.append(InvoiceResult(
            source=item.source,
            vendor=invoice.vendor_name,
            number=invoice.number,
            currency=invoice.currency,
            total=invoice.total,
            findings=findings,
        ))

    return AuditReport(invoices=results)
