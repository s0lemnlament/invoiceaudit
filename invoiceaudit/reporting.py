"""Render a self-contained HTML report for an accounts-payable reviewer."""

import csv
from collections import Counter
import io
from html import escape
from pathlib import Path

from invoiceaudit.models import AuditReport, Finding


def render_report(report: AuditReport) -> str:
    statuses = Counter(invoice.status for invoice in report.invoices)
    errors = ""
    if report.input_errors:
        issues = "".join(
            f"<li><code>{escape(error.source)}</code> — {escape(error.message)}</li>"
            for error in report.input_errors
        )
        errors = f'<aside><h2>Incomplete input ({len(report.input_errors)})</h2><ul>{issues}</ul></aside>'

    rows = []
    for invoice in report.invoices:
        findings = "".join(render_finding(finding) for finding in invoice.findings)
        if not findings:
            findings = "<p class='muted'>All configured checks passed.</p>"
        rows.append(f"""
        <article class="{invoice.status}">
            <header><div><h2>{escape(invoice.number)}</h2>
            <p>{escape(invoice.vendor)} · <code>{escape(invoice.source)}</code></p></div>
            <div class="amount">{escape(invoice.currency)} {invoice.total:,.2f}
            <span class="status">{invoice.status}</span></div></header>
            {findings}
        </article>""")
    cards = "".join(
        f'<div><strong>{statuses.get(status, 0)}</strong><span>{status.title()}</span></div>'
        for status in ("hold", "review", "clear")
    )
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>InvoiceAudit — Reconciliation report</title>
<style>
* {{ box-sizing: border-box }}
body {{ margin: 0; background: #f3f5f8; color: #172338; font: 16px/1.5 system-ui, sans-serif }}
main {{ max-width: 1000px; margin: auto; padding: 36px 20px 60px }}
h1 {{ font-size: 32px; margin: 0 }} h2 {{ font-size: 19px; margin: 0 }}
p {{ margin: 4px 0 }} code {{ font-size: 13px; overflow-wrap: anywhere }}
.stats {{ display: grid; grid-template-columns: repeat(3, 1fr); gap: 12px; margin: 26px 0 }}
.stats div {{ background: white; border: 1px solid #dce1e9; padding: 15px; border-radius: 8px }}
.stats strong {{ display: block; font-size: 26px }} .stats span, .muted {{ color: #526179 }}
article, aside {{ border: 1px solid #dce1e9; background: white; border-radius: 8px; padding: 19px; margin: 14px 0 }}
article header {{ display: flex; justify-content: space-between; gap: 15px; border-bottom: 1px solid #e8ebf0; padding-bottom: 12px }}
.amount {{ text-align: right; white-space: nowrap; font-weight: 600 }}
.status {{ display: block; text-transform: uppercase; margin-top: 5px; font-size: 13px; letter-spacing: 1px }}
.hold .status, aside {{ color: #a22434 }} .review .status {{ color: #8d5d10 }} .clear .status {{ color: #237b57 }}
.finding {{ padding: 12px 0; border-bottom: 1px solid #e8ebf0 }} .finding:last-child {{ border: 0 }}
.finding b {{ color: #333e51 }} .finding .values {{ color: #a22434 }}
.sources {{ color: #526179; display: block; font-size: 14px; margin-top: 5px }}
@media (max-width: 560px) {{ main {{ padding: 20px 12px }} .stats {{ gap: 6px }} article header {{ display: block }} .amount {{ text-align: left }} }}
</style></head>
<body><main><h1>InvoiceAudit</h1><p class="muted">Three-way reconciliation report · {len(report.invoices)} invoices</p>
<section class="stats" aria-label="Invoice status counts">{cards}</section>
{errors}
{"".join(rows)}
</main></body></html>"""


def render_finding(finding: Finding) -> str:
    values = ""
    if finding.expected is not None or finding.observed is not None:
        values = (
            f'<p class="values">Expected <b>{escape(finding.expected or "—")}</b>'
            f' · Observed <b>{escape(finding.observed or "—")}</b></p>'
        )
    sources = " · ".join(f"<code>{escape(source)}</code>" for source in finding.sources)
    return (
        f'<div class="finding"><b>{escape(finding.severity.upper())}</b> · '
        f'{escape(finding.message)}{values}<span class="sources">{sources}</span></div>'
    )


def write_report(report: AuditReport, output: Path):
    output.mkdir(parents=True, exist_ok=True)
    (output / "audit.json").write_text(report.model_dump_json(indent=2) + "\n", encoding="utf-8")
    (output / "audit.html").write_text(render_report(report), encoding="utf-8")


def invoice_summary_csv(report: AuditReport) -> str:
    def cell(value):
        if value.lstrip().startswith(("=", "+", "-", "@")) or value.startswith(("\t", "\r")):
            return "'" + value
        return value

    stream = io.StringIO(newline="")
    writer = csv.writer(stream)
    writer.writerow(["invoice", "vendor", "source", "currency", "total", "status", "blocking_findings", "review_findings"])
    for invoice in report.invoices:
        severities = Counter(finding.severity for finding in invoice.findings)
        writer.writerow([
            cell(invoice.number), cell(invoice.vendor), cell(invoice.source), invoice.currency,
            invoice.total, invoice.status, severities["block"], severities["review"],
        ])
    return stream.getvalue()
