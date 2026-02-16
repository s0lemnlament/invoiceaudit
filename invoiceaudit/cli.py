from argparse import ArgumentParser
from collections import Counter
import os
from pathlib import Path
import sys

from invoiceaudit.intake import load_manifest
from invoiceaudit.reconcile import reconcile
from invoiceaudit.reporting import invoice_summary_csv, write_report
from invoiceaudit.storage import save_audit


def main(argv: list[str] | None = None) -> int:
    parser = ArgumentParser(description="Three-way reconciliation of invoice batches.")
    parser.add_argument("manifest", type=Path, help="Manifest of input documents.")
    parser.add_argument("--out", type=Path, default=Path("reports"), help="Directory for JSON and HTML reports.")
    parser.add_argument("--model", help="Vision model for PDF/image files. JSON works offline.")
    parser.add_argument("--save", action="store_true", help="Persist this audit to DATABASE_URL.")
    parser.add_argument("--csv", action="store_true", help="Also write invoice-summary.csv.")
    parser.add_argument("--fail-on-hold", action="store_true", help="Return exit code 1 if invoices are held.")
    args = parser.parse_args(argv)
    database_url = os.environ.get("DATABASE_URL")
    if args.save and not database_url:
        parser.error("--save requires DATABASE_URL.")
    if args.model and not os.environ.get("OPENAI_API_KEY"):
        parser.error("--model requires OPENAI_API_KEY.")

    try:
        documents, errors = load_manifest(args.manifest, model=args.model)
        report = reconcile(documents)
        report.input_errors = errors
        write_report(report, args.out)
        if args.csv:
            (args.out / "invoice-summary.csv").write_bytes(invoice_summary_csv(report).encode("utf-8"))
    except (OSError, ValueError):
        print("Unable to read manifest or write report. Check the file format and paths.", file=sys.stderr)
        return 2

    counts = Counter(invoice.status for invoice in report.invoices)
    print(
        f"{len(report.invoices)} invoices · {counts['hold']} hold · "
        f"{counts['review']} review · {counts['clear']} clear · {len(errors)} input errors"
    )
    print(f"Reports: {args.out / 'audit.html'} and {args.out / 'audit.json'}")
    if args.save:
        try:
            run_id = save_audit(database_url, documents, report)
        except Exception as exc:
            print(f"Database write failed ({type(exc).__name__}); local reports retained.", file=sys.stderr)
            return 2
        print(f"Saved audit run: {run_id}")
    if not report.invoices or errors:
        return 2
    if args.fail_on_hold and counts["hold"]:
        return 1
    return 0
