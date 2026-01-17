"""Browser and HTTP upload flow for a local accounts-payable review."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import HTMLResponse
from starlette.concurrency import run_in_threadpool

from invoiceaudit.intake import MAX_BYTES, load_manifest
from invoiceaudit.models import AuditReport
from invoiceaudit.reconcile import reconcile
from invoiceaudit.reporting import render_report

app = FastAPI(title="InvoiceAudit", version="0.1.0")
DEMO = Path(__file__).parent.parent / "examples" / "demo" / "manifest.json"
MAX_UPLOADS = 100
MAX_TOTAL_BYTES = 100 * 1024 * 1024

INDEX = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>InvoiceAudit</title>
<style>
* { box-sizing: border-box }
body { margin: 0; background: #f3f5f8; color: #172338; font: 16px/1.5 system-ui, sans-serif }
main { margin: auto; max-width: 760px; padding: 48px 20px }
h1 { font-size: 34px; margin: 0 } h2 { font-size: 20px; margin: 0 }
p { color: #526179; margin: 8px 0 20px }
section,form { background: white; border: 1px solid #dce1e9; border-radius: 10px; padding: 26px; margin: 20px 0 }
label { display: block; font-weight: 600; margin: 16px 0 7px }
input[type=file] { width: 100%; padding: 12px; border: 1px solid #dce1e9; border-radius: 6px }
.actions { display: flex; flex-wrap: wrap; gap: 12px; align-items: center; margin-top: 20px }
button,a.button { background: #184e89; color: white; padding: 10px 20px; border: 0; border-radius: 6px;
font: inherit; text-decoration: none; font-weight: 600; cursor: pointer }
a { color: #184e89 } code { background: #f3f5f8; padding: 2px 6px; border-radius: 3px }
</style></head>
<body><main><h1>InvoiceAudit</h1>
<p>Find invoice discrepancies against purchase orders and received goods.</p>
<section><h2>Try a synthetic reconciliation batch</h2>
<p>Review a matched invoice, a duplicate, a pricing and receipt discrepancy, and a vendor-name variance.</p>
<a class="button" href="/demo">Run demonstration</a>
</section>
<form action="/audit" method="post" enctype="multipart/form-data">
<h2>Upload invoice batch</h2>
<p>Provide a JSON manifest and the JSON, PDF or image documents it lists. Use file names without directories.</p>
<label for="manifest">Manifest</label>
<input id="manifest" type="file" name="manifest" accept=".json" required>
<label for="documents">Purchase orders, receipts and invoices</label>
<input id="documents" type="file" name="files" accept=".json,.pdf,.png,.jpg,.jpeg,.webp" multiple required>
<label><input type="checkbox" name="extract_scans" value="true"> Extract scans using the configured vision model</label>
<div class="actions"><button type="submit">Run reconciliation</button>
<a href="/docs">API reference</a></div>
</form>
</main></body></html>"""


def run_audit(path: Path, model: str | None = None) -> AuditReport:
    documents, errors = load_manifest(path, model=model)
    report = reconcile(documents)
    report.input_errors = errors
    return report


async def uploaded_audit(
    manifest: UploadFile,
    files: list[UploadFile],
    extract_scans: bool,
) -> AuditReport:
    model = os.environ.get("OPENAI_MODEL") if extract_scans else None
    if extract_scans and (not model or not os.environ.get("OPENAI_API_KEY")):
        raise HTTPException(422, "Configure OPENAI_MODEL and OPENAI_API_KEY to extract scans.")
    if not files or len(files) > MAX_UPLOADS:
        raise HTTPException(422, f"Upload between 1 and {MAX_UPLOADS} documents.")

    with TemporaryDirectory() as temp:
        path = Path(temp)
        size = 0
        names = {"manifest.json"}
        manifest_bytes = await manifest.read(MAX_BYTES + 1)
        if len(manifest_bytes) > MAX_BYTES:
            raise HTTPException(413, "Manifest exceeds 20 MB.")
        size += len(manifest_bytes)
        (path / "manifest.json").write_bytes(manifest_bytes)

        for file in files:
            name = file.filename or ""
            if not name or Path(name).name != name or "\\" in name or name in {".", ".."}:
                raise HTTPException(422, "Document names must be plain file names.")
            if name in names:
                raise HTTPException(422, "Duplicate file names in upload.")
            names.add(name)
            content = await file.read(MAX_BYTES + 1)
            size += len(content)
            if len(content) > MAX_BYTES or size > MAX_TOTAL_BYTES:
                raise HTTPException(413, "Upload exceeds the per-file or total size limit.")
            (path / name).write_bytes(content)

        try:
            return await run_in_threadpool(run_audit, path / "manifest.json", model)
        except (ValueError, OSError) as exc:
            raise HTTPException(422, "Invalid manifest. See the input format in the README.") from exc


@app.get("/", response_class=HTMLResponse)
def index() -> str:
    return INDEX


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


@app.get("/demo", response_class=HTMLResponse)
def demo() -> str:
    return render_report(run_audit(DEMO))


@app.get("/api/demo", response_model=AuditReport)
def api_demo() -> AuditReport:
    return run_audit(DEMO)


@app.post("/api/audit", response_model=AuditReport)
async def api_audit(
    manifest: Annotated[UploadFile, File()],
    files: Annotated[list[UploadFile], File()],
    extract_scans: Annotated[bool, Form()] = False,
) -> AuditReport:
    return await uploaded_audit(manifest, files, extract_scans)


@app.post("/audit", response_class=HTMLResponse)
async def audit(
    manifest: Annotated[UploadFile, File()],
    files: Annotated[list[UploadFile], File()],
    extract_scans: Annotated[bool, Form()] = False,
) -> str:
    return render_report(await uploaded_audit(manifest, files, extract_scans))
