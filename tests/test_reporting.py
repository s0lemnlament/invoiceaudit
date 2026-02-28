import csv
import io
import unittest

from invoiceaudit.models import AuditReport, InvoiceResult
from invoiceaudit.reporting import invoice_summary_csv


class ReportingTests(unittest.TestCase):
    def test_summary_quotes_formulas_and_punctuation(self):
        invoice = InvoiceResult(source="batch,invoice.json", vendor="=1+1", number="INV-1",
                                currency="EUR", total="12.34", findings=[])
        row, = list(csv.DictReader(io.StringIO(invoice_summary_csv(AuditReport(invoices=[invoice])))))
        self.assertEqual(row["vendor"], "'=1+1")
        self.assertEqual(row["source"], "batch,invoice.json")
        self.assertEqual(row["total"], "12.34")
        self.assertEqual(row["blocking_findings"], "0")
