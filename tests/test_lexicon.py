from __future__ import annotations

import json
import shutil
import tempfile
import time
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from docx import Document
from fastapi.testclient import TestClient
from openpyxl import Workbook, load_workbook
from PIL import Image

from app.config import DATA_DIR
from app.detector import EntityDetector
from app.lexicon import LexiconPolicy, load_lexicon
from app.main import app
from app.masking import mask_document, replace_text
from app.models import ParsedDocument, TextBlock


class LexiconTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path_patch = patch("app.lexicon.LEXICON_PATH", Path(self.temp.name) / "lexicon.json")
        self.path_patch.start()
        self.client = TestClient(app)
        self.task_ids = []

    def tearDown(self):
        for task_id in self.task_ids:
            shutil.rmtree(DATA_DIR / task_id, ignore_errors=True)
        self.path_patch.stop()
        self.temp.cleanup()

    def _add(self, kind, term):
        response = self.client.post(f"/api/v1/lexicon/{kind}", json={"term": term})
        self.assertEqual(response.status_code, 200, response.text)

    def _upload(self, filename, content):
        response = self.client.post("/api/v1/structured/files", files={"file": (filename, content)})
        self.assertEqual(response.status_code, 200, response.text)
        task_id = response.json()["task_id"]
        self.task_ids.append(task_id)
        return task_id

    def _wait(self, task_id):
        for _ in range(100):
            task = self.client.get(f"/api/v1/structured/tasks/{task_id}").json()
            if task["status"] in {"completed", "failed"}:
                return task
            time.sleep(0.05)
        self.fail("词库任务超时")

    def test_crud_txt_import_export_restore_and_validation(self):
        self._add("whitelist", "星河科技")
        self._add("whitelist", "星河科技")
        imported = self.client.post("/api/v1/lexicon/blacklist/import", files={
            "file": ("terms.txt", "内部代号\n机密词\n内部代号\n".encode("utf-8-sig")),
        })
        self.assertEqual(imported.status_code, 200, imported.text)
        self.assertEqual(imported.json()["blacklist"], ["内部代号", "机密词"])
        self.assertEqual(imported.json()["whitelist"], ["星河科技"])
        self.assertEqual(load_lexicon()["blacklist"], ["内部代号", "机密词"])
        exported = self.client.get("/api/v1/lexicon/export")
        self.assertEqual(exported.status_code, 200)
        self.assertEqual(json.loads(exported.content)["whitelist"], ["星河科技"])
        deleted = self.client.delete("/api/v1/lexicon/blacklist", params={"term": "机密词"})
        self.assertEqual(deleted.json()["blacklist"], ["内部代号"])
        restored = self.client.put("/api/v1/lexicon", json=json.loads(exported.content))
        self.assertEqual(restored.json()["blacklist"], ["内部代号", "机密词"])
        self.assertEqual(self.client.post("/api/v1/lexicon/whitelist", json={"term": "\n"}).status_code, 422)
        self.assertEqual(self.client.post("/api/v1/lexicon/blacklist/import", files={
            "file": ("terms.csv", b"secret")}).status_code, 415)
        self.assertEqual(self.client.put("/api/v1/lexicon", json={"whitelist": [], "blacklist": [42]}).status_code, 422)

    def test_document_whitelist_blacklist_precedence_and_docx_export(self):
        self._add("whitelist", "张三")
        self._add("blacklist", "张三")
        self._add("blacklist", "内部代号")
        policy = LexiconPolicy(load_lexicon())
        block = TextBlock("p:0", "姓名：张三 手机：13800138000 内部代号", "docx")
        entities = EntityDetector().detect_block(block, use_ner=False, policy=policy)
        self.assertEqual({entity.type for entity in entities}, {"PHONE", "BLACKLIST"})
        masked = replace_text(block.text, entities)
        self.assertIn("张三", masked)
        self.assertNotIn("内部代号", masked)

        doc = Document()
        doc.add_paragraph("  姓名：张三 手机：13800138000 内部代号")
        stream = BytesIO()
        doc.save(stream)
        response = self.client.post("/api/v1/files", files={"file": ("source.docx", stream.getvalue())})
        self.assertEqual(response.status_code, 200, response.text)
        job_id = response.json()["job_id"]
        self.task_ids.append(job_id)
        self.assertEqual(response.json()["risk"]["counts"], {"PHONE": 1, "BLACKLIST": 1})
        result = self.client.get(f"/api/v1/jobs/{job_id}/download?kind=masked")
        output = Document(BytesIO(result.content)).paragraphs[0].text
        self.assertTrue(output.startswith("  姓名：张三"))
        self.assertIn("138****8000", output)
        self.assertNotIn("内部代号", output)

    def test_structured_whitelist_and_forced_blacklist_in_unselected_fields(self):
        self._add("whitelist", "星河科技")
        self._add("blacklist", "绝密")
        source = "name,note,other\n星河科技,星河科技-绝密,普通\n张三,绝密资料,星河科技\n星河科技-13800138000,普通,公开\n".encode("utf-8")
        task_id = self._upload("sample.csv", source)
        response = self.client.post(f"/api/v1/structured/tasks/{task_id}/execute", json={
            "rules": [{"field": "name", "algorithm": "mask", "keep_start": 0, "keep_end": 0}],
        })
        self.assertEqual(response.status_code, 200, response.text)
        task = self._wait(task_id)
        self.assertEqual(task["status"], "completed", task.get("error"))
        self.assertEqual(task["blacklist_hits"], 2)
        self.assertEqual(task["lexicon_overrides"], 2)
        output = self.client.get(f"/api/v1/structured/tasks/{task_id}/download").content.decode("utf-8-sig")
        self.assertIn("星河科技,星河科技-**,普通", output)
        self.assertIn("**,**资料,星河科技", output)
        self.assertIn("星河科技************,普通,公开", output)
        response = self.client.post(f"/api/v1/structured/tasks/{task_id}/execute", json={
            "rules": [{"field": "name", "algorithm": "aes-128"}],
        })
        self.assertEqual(response.status_code, 200, response.text)
        rerun = self._wait(task_id)
        self.assertEqual(rerun["status"], "completed")
        self.assertEqual(rerun["lexicon_overrides"], 2)
        output = self.client.get(f"/api/v1/structured/tasks/{task_id}/download").content.decode("utf-8-sig")
        self.assertIn("星河科技************,普通,公开", output)
        self.assertIn("aes-128:gcm:", output)

    def test_blacklist_only_job_and_excel_preserves_formula(self):
        self._add("blacklist", "绝密")
        task_id = self._upload("notes.json", b'{"note":"\\u7edd\\u5bc6 data","count":5}')
        response = self.client.post(f"/api/v1/structured/tasks/{task_id}/execute", json={"rules": []})
        self.assertEqual(response.status_code, 200, response.text)
        task = self._wait(task_id)
        self.assertEqual(task["status"], "completed", task.get("error"))
        output = json.loads(self.client.get(f"/api/v1/structured/tasks/{task_id}/download").content)
        self.assertEqual(output, {"note": "** data", "count": 5})
        response = self.client.post(f"/api/v1/structured/tasks/{task_id}/one-click", json={})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["rules"], [])
        self.assertEqual(self._wait(task_id)["status"], "completed")

        book = Workbook()
        sheet = book.active
        sheet.append(["name", "note", "formula"])
        sheet.append(["公开", "绝密资料", "=LEN(A2)"])
        stream = BytesIO()
        book.save(stream)
        task_id = self._upload("notes.xlsx", stream.getvalue())
        response = self.client.post(f"/api/v1/structured/tasks/{task_id}/execute", json={"rules": []})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self._wait(task_id)["status"], "completed")
        output = load_workbook(BytesIO(self.client.get(f"/api/v1/structured/tasks/{task_id}/download").content))
        self.assertEqual(output.active["B2"].value, "**资料")
        self.assertEqual(output.active["C2"].value, "=LEN(A2)")
        output.close()

    def test_blacklist_overrides_ff3_format_for_hit(self):
        self._add("blacklist", "138")
        task_id = self._upload("phone.csv", b"phone\n13800138000\n")
        response = self.client.post(f"/api/v1/structured/tasks/{task_id}/execute", json={"rules": [
            {"field": "phone", "algorithm": "ff3-1", "radix": "10", "tweak": "CBD09280979564"},
        ]})
        self.assertEqual(response.status_code, 200, response.text)
        task = self._wait(task_id)
        self.assertEqual(task["status"], "completed", task.get("error"))
        self.assertEqual(task["lexicon_overrides"], 1)
        self.assertEqual(task["preview"][0]["after"]["phone"][:3], "***")
        self.assertNotIn("phone", task["preview"][0]["integrity_tags"])

    def test_ocr_mixed_line_uses_partial_box(self):
        policy = LexiconPolicy({"whitelist": ["企业"], "blacklist": ["绝密"]})
        block = TextBlock("image:0", "企业绝密", "ocr", page=1, bbox=(0, 0, 80, 20))
        entities = EntityDetector().detect_block(block, use_ner=False, policy=policy)
        self.assertEqual(len(entities), 1)
        self.assertEqual(entities[0].type, "BLACKLIST")
        self.assertEqual(entities[0].bbox, (40, 0, 80, 20))
        source = Path(self.temp.name) / "source.png"
        output = Path(self.temp.name) / "masked.png"
        Image.new("RGB", (80, 20), "white").save(source)
        mask_document(ParsedDocument(source, "image", [block]), entities, output, policy)
        with Image.open(output) as image:
            self.assertEqual(image.getpixel((20, 10)), (255, 255, 255))
            self.assertEqual(image.getpixel((60, 10)), (0, 0, 0))

    def test_overlapping_whitelist_occurrences_are_all_protected(self):
        policy = LexiconPolicy({"whitelist": ["ABC", "BCDE"], "blacklist": ["CDE"]})
        self.assertEqual(policy.white_spans("ABCDE"), [(0, 3), (1, 5)])
        self.assertEqual(policy.black_spans("ABCDE"), [])


if __name__ == "__main__":
    unittest.main()
