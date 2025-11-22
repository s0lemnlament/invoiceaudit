"""Optional persistent audit ledger, with documents and findings saved atomically."""

from uuid import uuid4

from invoiceaudit.models import AuditReport, SourcedDocument


def save_audit(database_url: str, documents: list[SourcedDocument], report: AuditReport) -> str:
    import psycopg
    from psycopg.types.json import Jsonb

    run_id = str(uuid4())
    with psycopg.connect(database_url) as conn:
        with conn.cursor() as cur:
            cur.execute("""
                CREATE TABLE IF NOT EXISTS invoice_audit_runs (
                    id UUID PRIMARY KEY,
                    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                    report JSONB NOT NULL
                )
            """)
            cur.execute("""
                CREATE TABLE IF NOT EXISTS invoice_audit_documents (
                    run_id UUID NOT NULL REFERENCES invoice_audit_runs(id),
                    source TEXT NOT NULL,
                    sha256 TEXT NOT NULL,
                    record JSONB NOT NULL
                )
            """)
            cur.execute(
                "INSERT INTO invoice_audit_runs (id, report) VALUES (%s, %s)",
                (run_id, Jsonb(report.model_dump(mode="json"))),
            )
            cur.executemany(
                """
                INSERT INTO invoice_audit_documents (run_id, source, sha256, record)
                VALUES (%s, %s, %s, %s)
                """,
                [
                    (
                        run_id,
                        document.source,
                        document.sha256,
                        Jsonb(document.model_dump(mode="json")),
                    )
                    for document in documents
                ],
            )
    return run_id
