from __future__ import annotations

import shutil
import unittest
from io import BytesIO

from docx import Document
from fastapi.testclient import TestClient

from app.config import DATA_DIR
from app.main import app


class ApiIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)
        self.job_id = None

    def tearDown(self):
        if self.job_id:
            shutil.rmtree(DATA_DIR / self.job_id, ignore_errors=True)

    def test_docx_upload_masks_text_and_returns_report(self):
        document = Document()
        document.add_paragraph("姓名：张三 手机：13800138000 地址：上海市浦东新区世纪大道100号")
        source = BytesIO()
        document.save(source)

        response = self.client.post(
            "/api/v1/files",
            files={"file": ("客户资料.docx", source.getvalue(), "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
        )
        self.assertEqual(response.status_code, 200, response.text)
        result = response.json()
        self.job_id = result["job_id"]
        self.assertEqual(result["risk"]["level"], "high")
        self.assertEqual({item["type"] for item in result["entities"]}, {"NAME", "PHONE", "ADDRESS"})

        masked_response = self.client.get(result["downloads"]["masked"])
        self.assertEqual(masked_response.status_code, 200)
        masked_document = Document(BytesIO(masked_response.content))
        masked_text = "\n".join(paragraph.text for paragraph in masked_document.paragraphs)
        self.assertIn("张*", masked_text)
        self.assertIn("138****8000", masked_text)

        report_response = self.client.get(result["downloads"]["report"])
        self.assertIn("客户资料.docx", report_response.text)

    def test_rejects_unsupported_extension(self):
        response = self.client.post("/api/v1/files", files={"file": ("notes.txt", b"hello", "text/plain")})
        self.assertEqual(response.status_code, 415)

    def test_rejects_invalid_job_identifier(self):
        response = self.client.get("/api/v1/jobs/not-a-job")
        self.assertEqual(response.status_code, 404)


if __name__ == "__main__":
    unittest.main()
