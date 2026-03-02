# InvoiceAudit

Accounts payable teams need to establish that an invoice corresponds to an approved purchase order and goods actually received before releasing payment. InvoiceAudit reconciles a batch of invoices, purchase orders and delivery receipts, then produces reviewable findings with the document names and the values behind each discrepancy.

It checks for duplicate invoices, missing or ambiguous purchase orders, vendor and currency mismatches, payment terms, prices, quantities already billed and missing receipts. It independently recomputes line totals, subtotal, tax and total with decimal arithmetic.

## Run locally

Requires Python 3.10+.

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e .
uvicorn invoiceaudit.web:app --reload
```

Open [http://localhost:8000](http://localhost:8000) and run the demonstration, or upload your own batch. The API reference is available at [http://localhost:8000/docs](http://localhost:8000/docs).

The included demonstration works offline with structured JSON files. No API key, account or database is required.

For batch automation, the same engine is available from the terminal.

```bash
python -m invoiceaudit examples/demo/manifest.json --out reports
```

The command creates `reports/audit.json` and a browser-readable `reports/audit.html`. Add `--csv` to produce `reports/invoice-summary.csv` with invoice status and finding counts. For automation, `--fail-on-hold` returns code 1 when held invoices are present; reports are still written. Input errors or missing invoices return code 2.

## Demonstration results

All example companies and transactions are synthetic. The supplied documents produce the following findings:

| Invoice | Result | What the reviewer sees |
|---|---|---|
| ATL-2948 | Clear | PO prices, receipts, totals and terms all match |
| ATL-2948 (copy) | Hold | Duplicate invoice number and file content |
| HMC-6304 | Hold | Incorrect line total, tax and subtotal, changed price and payment terms, and 40 billed items against 30 received |
| JSE-4183 | Review | Vendor name differs despite matching vendor ID |

Every finding refers to the invoice and relevant purchase order, receipt or prior invoice file.

A clear result means the configured checks passed. A hold indicates a blocking discrepancy. A review indicates a potential issue requiring a human decision.

## Import your own batch

The manifest declares which document files to read and their types. Files are relative to the manifest directory.

```json
{
  "entries": [
    {"file": "po-0617.json", "kind": "purchase_order"},
    {"file": "grn-9034.json", "kind": "receipt"},
    {"file": "inv-atl-2948.json", "kind": "invoice"}
  ]
}
```

See [examples/demo](examples/demo) for the structured document format. In addition to JSON, the optional extraction mode accepts PDF, PNG, JPEG and WebP files.

To submit the same manifest via FastAPI:

```bash
curl -X POST http://localhost:8000/api/audit \
  -F manifest=@examples/demo/manifest.json \
  -F files=@examples/demo/po-0617.json \
  -F files=@examples/demo/grn-9034.json \
  -F files=@examples/demo/inv-atl-2948.json
```

This example deliberately uploads only part of the full manifest. The response includes the missing-file errors. Supply every manifest entry to reconcile a complete batch.

## Multimodal document extraction

Install the optional OpenAI SDK and configure a model that supports vision and structured outputs.

```bash
pip install -e '.[ai]'
export OPENAI_API_KEY='your-api-key'
export OPENAI_MODEL='gpt-4.1-mini'
```

Restart the web server and check **Extract scans** while uploading a batch, or use the CLI:

```bash
python -m invoiceaudit examples/demo/pdf-manifest.json --model "$OPENAI_MODEL"
```

The alternate demo manifest contains a real synthetic invoice PDF. The other documents remain in JSON for a mixed batch.

The model transcribes document fields into a Pydantic schema. The original amount printed on a document is retained, even when it is inconsistent with the other fields. Input errors are collected per document, and all monetary comparisons take place in the deterministic reconciliation engine.

Only use extraction with documents you are authorized to submit to the configured API. The app does not send JSON inputs to the model.

## Optional PostgreSQL audit history

Every audit run can optionally be persisted as a single transaction with normalized documents, source file hashes and its final report.

```bash
docker compose up -d
pip install -e '.[postgres]'
export DATABASE_URL='postgresql://invoiceaudit:local-dev-only@localhost:5433/invoiceaudit'
python -m invoiceaudit examples/demo/manifest.json --save
```

The command creates the tables if needed. The local report is still available if the database write fails. The web upload flow uses temporary files and returns the report directly.

## Design

```text
Manifest + documents
        |
        +-- JSON exports ----------+
        +-- PDF/image extraction --+
                                   |
                          Pydantic validation
                                   |
                    deterministic reconciliation
                                   |
                      JSON + HTML audit report
                                   |
                  optional PostgreSQL audit ledger
```

The reconciliation processes invoices in issue-date order, then by manifest order for ties. It accumulates quantities billed against each PO and SKU. Exact duplicates are held and excluded from cumulative quantities. Similar same-day invoices are flagged for review. Receipts after invoice issue are excluded, and duplicate receipt identifiers are counted once. Prices and quantities are matched by exact normalized identifiers. Incorrect or incomplete input produces explicit findings or intake errors.

## Tests

```bash
pip install -e '.[test]'
python -m unittest discover -s tests -v
```

Coverage includes the full demo batch, partial invoices, repeated receipts, invalid totals, missing documents, ambiguous orders, vendor and currency mismatches, HTML escaping, error reporting and multipart HTTP import. The live vision model is not exercised by the offline suite. The optional PostgreSQL flow is also documented above and was checked against a local PostgreSQL 17 container using the synthetic batch.

## Limitations

- Documents must contain vendor ID, PO number, SKU and the required amounts. A model extraction that cannot supply a valid record is reported as an error. Extracted fields still require human verification before approving payment.
- The demo handles USD, EUR and GBP, single-currency POs, a single tax rate per invoice, positive invoice lines, receipt-at-issue and per-line rounding to two decimal places. Credit notes, freight allowances, cross-currency settlement and jurisdiction-specific taxes are out of scope.
- Duplicate detection and cumulative quantities are computed within the supplied batch. Include historical invoices and receipts in the batch when reconciling partial orders. The optional audit ledger records runs and is not yet a live AP system of record.
- Before a team relies on a result, resolve any intake errors. The service has no login or approval workflow and is intended for local evaluation with synthetic data.
