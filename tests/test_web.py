import json
from pathlib import Path
import unittest

from fastapi.testclient import TestClient

from invoiceaudit.web import app, DEMO


class WebTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)

    def test_demo_page_and_report(self):
        self.assertIn("Upload invoice batch", self.client.get("/").text)
        response = self.client.get("/api/demo")
        self.assertEqual(response.status_code, 200)
        self.assertEqual([invoice["status"] for invoice in response.json()["invoices"]],
                         ["clear", "hold", "hold", "review"])
        self.assertIn("HMC-6304", self.client.get("/demo").text)

    def test_api_multipart(self):
        original = json.loads(DEMO.read_text())
        selected = original["entries"][:3]
        manifest = {"entries": selected}
        uploads = [("manifest", ("manifest.json", json.dumps(manifest), "application/json"))]
        for entry in selected:
            name = entry["file"]
            uploads.append(("files", (name, (DEMO.parent / name).read_bytes(), "application/json")))
        response = self.client.post("/api/audit", files=uploads)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["invoices"][0]["status"], "clear")

    def test_missing_document_reports_incomplete_batch(self):
        manifest = {"entries": [{"file": "missing.json", "kind": "invoice"}]}
        response = self.client.post("/api/audit", files=[
            ("manifest", ("manifest.json", json.dumps(manifest), "application/json")),
            ("files", ("extra.json", "{}", "application/json")),
        ])
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["input_errors"][0]["source"], "missing.json")

    def test_invalid_upload_rejected(self):
        response = self.client.post("/api/audit", files=[
            ("manifest", ("manifest.json", "{}", "application/json")),
            ("files", ("../file.json", "{}", "application/json")),
        ])
        self.assertEqual(response.status_code, 422)


if __name__ == "__main__":
    unittest.main()
