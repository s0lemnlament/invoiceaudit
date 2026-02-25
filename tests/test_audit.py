from datetime import date
from decimal import Decimal
import json
import csv
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from pydantic import ValidationError

from invoiceaudit.cli import main
from invoiceaudit.intake import load_manifest
from invoiceaudit.models import Invoice, DocumentType, SourcedDocument
from invoiceaudit.reconcile import money, reconcile
from invoiceaudit.reporting import render_report

DEMO = Path(__file__).parent.parent / "examples" / "demo" / "manifest.json"


def baseline() -> list[SourcedDocument]:
    documents, errors = load_manifest(DEMO)
    assert not errors
    return documents[:3]


def with_invoice_number(item: SourcedDocument, number: str, source: str) -> SourcedDocument:
    clone = item.model_copy(deep=True)
    clone.document.number = number
    clone.source = source
    clone.sha256 = "f" * 64
    return clone


def codes(result):
    return {finding.code for finding in result.findings}


class AuditTests(unittest.TestCase):
    def test_demo_expected_scenarios(self):
        documents, errors = load_manifest(DEMO)
        report = reconcile(documents)
        self.assertEqual(errors, [])
        self.assertEqual([item.status for item in report.invoices], ["clear", "hold", "hold", "review"])
        self.assertEqual(codes(report.invoices[1]), {"duplicate_invoice"})
        self.assertEqual(
            codes(report.invoices[2]),
            {"unit_price", "line_total", "subtotal", "tax", "total", "payment_terms", "unreceived_quantity"},
        )
        self.assertEqual(codes(report.invoices[3]), {"vendor_name"})

    def test_financial_arithmetic_half_up(self):
        self.assertEqual(money(Decimal("2.675")), Decimal("2.68"))
        self.assertEqual(money(Decimal("0.005")), Decimal("0.01"))
        order, receipt, invoice = baseline()
        invoice.document.lines[0].line_total += Decimal("0.01")
        result = reconcile([order, receipt, invoice]).invoices[0]
        self.assertEqual(codes(result), {"line_total"})

    def test_partial_invoices_consume_goods_receipts_across_batch(self):
        order, receipt, invoice = baseline()
        invoice.document.lines = [invoice.document.lines[0]]
        line = invoice.document.lines[0]
        line.quantity = Decimal(55)
        line.line_total = Decimal("1347.50")
        invoice.document.subtotal = line.line_total
        invoice.document.tax = Decimal("269.50")
        invoice.document.total = Decimal("1617.00")
        second = with_invoice_number(invoice, "ATL-2949", "second.json")
        second.document.issued_on = date(2026, 6, 11)
        second.document.due_on = date(2026, 7, 11)
        result = reconcile([order, receipt, invoice, second]).invoices
        self.assertEqual(result[0].status, "clear")
        self.assertIn("excess_order_quantity", codes(result[1]))
        self.assertIn("unreceived_quantity", codes(result[1]))
        evidence = next(finding.sources for finding in result[1].findings if finding.code == "unreceived_quantity")
        self.assertIn(invoice.source, evidence)

    def test_duplicate_receipt_is_not_counted_twice(self):
        order, receipt, invoice = baseline()
        receipt.document.lines[0].quantity = Decimal(55)
        duplicate = receipt.model_copy(deep=True)
        duplicate.source = "duplicate-receipt.json"
        result = reconcile([order, receipt, duplicate, invoice]).invoices[0]
        self.assertIn("unreceived_quantity", codes(result))
        self.assertIn("duplicate_receipt", codes(result))

    def test_receipt_must_precede_invoice(self):
        order, receipt, invoice = baseline()
        receipt.document.received_on = date(2026, 6, 15)
        result = reconcile([order, receipt, invoice]).invoices[0]
        self.assertEqual(codes(result), {"unreceived_quantity"})

    def test_order_and_receipt_dates_are_checked(self):
        order, receipt, invoice = baseline()
        order.document.issued_on = invoice.document.issued_on.replace(day=20)
        result = reconcile([order, receipt, invoice]).invoices[0]
        self.assertIn("po_date", codes(result))
        self.assertIn("receipt_date", codes(result))
        self.assertIn("unreceived_quantity", codes(result))

    def test_payment_term_overflow_is_a_finding(self):
        order, receipt, invoice = baseline()
        invoice.document.issued_on = date.max
        result = reconcile([order, receipt, invoice]).invoices[0]
        self.assertIn("payment_terms", codes(result))

    def test_no_purchase_order(self):
        invoice = baseline()[-1]
        result = reconcile([invoice]).invoices[0]
        self.assertEqual(codes(result), {"missing_po"})

    def test_ambiguous_orders(self):
        order, receipt, invoice = baseline()
        another = order.model_copy(deep=True)
        another.source = "second-po.json"
        result = reconcile([order, another, receipt, invoice]).invoices[0]
        self.assertEqual(codes(result), {"ambiguous_po"})

    def test_currency_and_vendor_mismatch(self):
        order, receipt, invoice = baseline()
        invoice.document.currency = "EUR"
        invoice.document.vendor_id = "V-8888"
        result = reconcile([order, receipt, invoice]).invoices[0]
        self.assertEqual(codes(result), {"currency_mismatch", "vendor_mismatch"})

    def test_possible_duplicate_review(self):
        order, receipt, invoice = baseline()
        invoice.document.lines[0].quantity = Decimal(40)
        invoice.document.lines[0].line_total = Decimal("980")
        invoice.document.lines = [invoice.document.lines[0]]
        invoice.document.subtotal = Decimal("980")
        invoice.document.tax = Decimal("196")
        invoice.document.total = Decimal("1176")
        second = with_invoice_number(invoice, "ATL-2950", "second.json")
        result = reconcile([order, receipt, invoice, second]).invoices[1]
        self.assertEqual(codes(result), {"possible_duplicate"})
        self.assertEqual(result.status, "review")

    def test_invalid_decimal_and_unknown_fields(self):
        invoice = baseline()[-1].document.model_dump(mode="json")
        invoice["total"] = "999.001"
        invoice["extra_column"] = "unexpected"
        with self.assertRaises(ValidationError):
            Invoice.model_validate(invoice)

    def test_html_escapes_vendor_values(self):
        order, receipt, invoice = baseline()
        invoice.document.vendor_name = "<script>alert(1)</script>"
        html = render_report(reconcile([order, receipt, invoice]))
        self.assertIn("&lt;script&gt;", html)
        self.assertNotIn("<script>", html)

    def test_manifest_reports_missing_invalid_and_scan_inputs(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            (path / "bad.json").write_text('{"kind":"receipt"}')
            (path / "scan.pdf").write_bytes(b"fake")
            manifest = {
                "entries": [
                    {"file": "bad.json", "kind": "receipt"},
                    {"file": "missing.json", "kind": "invoice"},
                    {"file": "scan.pdf", "kind": "invoice"},
                    {"file": "../escape.json", "kind": "invoice"},
                ]
            }
            (path / "manifest.json").write_text(json.dumps(manifest))
            documents, errors = load_manifest(path / "manifest.json")
            self.assertFalse(documents)
            self.assertEqual(len(errors), 4)

    def test_manifest_aliases_do_not_import_documents_twice(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            invoice = baseline()[-1].document
            (path / "invoice.json").write_text(invoice.model_dump_json())
            (path / "manifest.json").write_text(json.dumps({"entries": [
                {"file": "invoice.json", "kind": "invoice"},
                {"file": "./invoice.json", "kind": "invoice"},
            ]}))
            documents, errors = load_manifest(path / "manifest.json")
            self.assertEqual(len(documents), 1)
            self.assertEqual(len(errors), 1)
            self.assertIn("more than once", errors[0].message)

    def test_mismatched_extracted_document_type_is_reported(self):
        order = baseline()[0].document
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            (path / "scan.pdf").write_bytes(b"PDF document")
            (path / "manifest.json").write_text(json.dumps({"entries": [
                {"file": "scan.pdf", "kind": "invoice"},
            ]}))
            with patch("invoiceaudit.intake.multimodal_extract", return_value=order):
                documents, errors = load_manifest(path / "manifest.json", model="model")
            self.assertEqual(documents, [])
            self.assertIn("kind differs", errors[0].message)

    def test_multimodal_manifest_uses_provider(self):
        invoice = baseline()[-1].document
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            (path / "scan.pdf").write_bytes(b"PDF document")
            (path / "manifest.json").write_text(json.dumps({
                "entries": [{"file": "scan.pdf", "kind": "invoice"}]
            }))
            with patch("invoiceaudit.intake.multimodal_extract", return_value=invoice) as extract:
                documents, errors = load_manifest(path / "manifest.json", model="vision-model")
            self.assertEqual(errors, [])
            self.assertEqual(documents[0].extraction, "multimodal")
            extract.assert_called_once_with((path / "scan.pdf").resolve(), b"PDF document", DocumentType.invoice, "vision-model")

    def test_cli_csv_and_hold_exit_status(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            status = main([str(DEMO), "--out", str(path), "--csv", "--fail-on-hold"])
            self.assertEqual(status, 1)
            with (path / "invoice-summary.csv").open(newline="") as stream:
                rows = list(csv.DictReader(stream))
            self.assertEqual([row["status"] for row in rows], ["clear", "hold", "hold", "review"])
            self.assertEqual(rows[1]["blocking_findings"], "1")
            self.assertTrue((path / "audit.json").exists())

    def test_cli_writes_both_formats(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            self.assertEqual(main([str(DEMO), "--out", str(path)]), 0)
            report = json.loads((path / "audit.json").read_text())
            self.assertEqual(report["invoices"][1]["status"], "hold")
            self.assertIn("InvoiceAudit", (path / "audit.html").read_text())


if __name__ == "__main__":
    unittest.main()
