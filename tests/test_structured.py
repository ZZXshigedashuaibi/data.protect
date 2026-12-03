from __future__ import annotations

import shutil
import json
import time
import unittest
from io import BytesIO
from unittest.mock import patch

from fastapi.testclient import TestClient
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill

from app.config import DATA_DIR
from app.main import app


class FakeMySQLCursor:
    description = (("phone",), ("email",))

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def execute(self, _query):
        return 2

    def fetchall(self):
        return [("13800138000", "zhangsan@example.com"), ("13900139000", "lisiwang@example.com")]

    def __iter__(self):
        return iter(self.fetchall())


class FakeMySQLConnection:
    def cursor(self):
        return FakeMySQLCursor()

    def close(self):
        pass


class StructuredApiTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)
        self.task_id = None

    def tearDown(self):
        if self.task_id:
            shutil.rmtree(DATA_DIR / self.task_id, ignore_errors=True)

    def _source_workbook(self) -> bytes:
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "客户资料"
        sheet.append(["手机号", "身份证", "邮箱", "说明"])
        sheet.append(["13800138000", "11010519900101123X", "zhangsan@example.com", "原样"])
        sheet["A2"].font = Font(bold=True, color="FF0000")
        sheet["A2"].fill = PatternFill("solid", fgColor="FFFF00")
        sheet["D3"] = "=LEN(A2)"
        sheet.merge_cells("E1:F1")
        sheet["E1"] = "合并标题"
        stream = BytesIO()
        workbook.save(stream)
        return stream.getvalue()

    def _wait_for_task(self) -> dict:
        for _ in range(100):
            task = self.client.get(f"/api/v1/structured/tasks/{self.task_id}").json()
            if task["status"] in {"completed", "failed"}:
                return task
            time.sleep(0.05)
        self.fail("结构化任务超时")

    def test_xlsx_execution_preserves_structure_and_supports_irreversible_rule(self):
        response = self.client.post(
            "/api/v1/structured/files",
            files={"file": ("客户资料.xlsx", self._source_workbook(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
        )
        self.assertEqual(response.status_code, 200, response.text)
        task = response.json()
        self.task_id = task["task_id"]
        rules = [
            {"field": "手机号", "algorithm": "ff3-1", "radix": "10", "tweak": "CBD09280979564", "reversible": True},
            {"field": "身份证", "algorithm": "ff3-1", "radix": "10", "tweak": "1234567890ABCD", "reversible": False},
            {"field": "邮箱", "algorithm": "ff3-1", "radix": "auto", "tweak": "00112233445566", "reversible": True},
        ]
        response = self.client.post(f"/api/v1/structured/tasks/{self.task_id}/execute", json={"rules": rules})
        self.assertEqual(response.status_code, 200, response.text)
        for _ in range(100):
            task = self.client.get(f"/api/v1/structured/tasks/{self.task_id}").json()
            if task["status"] in {"completed", "failed"}:
                break
            time.sleep(0.05)
        self.assertEqual(task["status"], "completed", task.get("error"))
        self.assertIsNone(next(rule for rule in task["rules"] if rule["field"] == "身份证")["key_id"])
        self.assertIsNotNone(next(rule for rule in task["rules"] if rule["field"] == "手机号")["key_id"])

        download = self.client.get(f"/api/v1/structured/tasks/{self.task_id}/download")
        self.assertEqual(download.status_code, 200)
        output = load_workbook(BytesIO(download.content), data_only=False)
        sheet = output["客户资料"]
        self.assertNotEqual(sheet["A2"].value, "13800138000")
        self.assertEqual(len(sheet["A2"].value), 11)
        self.assertTrue(sheet["A2"].font.bold)
        self.assertEqual(sheet["A2"].font.color.rgb, "00FF0000")
        self.assertEqual(sheet["A2"].fill.fgColor.rgb, "00FFFF00")
        self.assertEqual(sheet["D3"].value, "=LEN(A2)")
        self.assertIn("E1:F1", {str(item) for item in sheet.merged_cells.ranges})
        self.assertTrue(sheet["B2"].value.endswith("X"))
        self.assertTrue(sheet["C2"].value.endswith("@example.com"))
        output.close()

    def test_key_rotation_invalidates_old_key(self):
        response = self.client.post(
            "/api/v1/structured/files", files={"file": ("data.csv", b"phone\n13800138000\n", "text/csv")}
        )
        task = response.json()
        self.task_id = task["task_id"]
        key = self.client.post("/api/v1/fpe/keys", json={"task_id": self.task_id, "field": "phone"}).json()
        rotated = self.client.post(f"/api/v1/fpe/keys/{key['key_id']}/rotate")
        self.assertEqual(rotated.status_code, 200, rotated.text)
        self.assertEqual(rotated.json()["old_key_status"], "destroyed")

    def test_one_click_selects_safe_fields_and_skips_unsupported_values(self):
        source = (
            "phone,email,mixed,note,short\n"
            "13800138000,zhangsan@example.com,AB-123456-cdefgh,中文备注,abc\n"
            "13900139000,lisiwang@example.com,CD-654321-abcdef,其他内容,xyz\n"
        ).encode("utf-8")
        response = self.client.post("/api/v1/structured/files", files={"file": ("auto.csv", source, "text/csv")})
        self.assertEqual(response.status_code, 200, response.text)
        self.task_id = response.json()["task_id"]
        response = self.client.post(f"/api/v1/structured/tasks/{self.task_id}/one-click", json={})
        self.assertEqual(response.status_code, 200, response.text)
        selected = {rule["field"] for rule in response.json()["rules"]}
        self.assertEqual(selected, {"phone", "email", "mixed"})
        self.assertTrue(all(rule["reversible"] for rule in response.json()["rules"]))
        for _ in range(100):
            task = self.client.get(f"/api/v1/structured/tasks/{self.task_id}").json()
            if task["status"] in {"completed", "failed"}:
                break
            time.sleep(0.05)
        self.assertEqual(task["status"], "completed", task.get("error"))
        self.assertEqual(task["rows_processed"], 2)

    def test_one_click_selects_each_algorithm_and_reexecutes_task(self):
        source = "phone,name,note\n13800138000,张三,内部资料\n".encode("utf-8")
        response = self.client.post("/api/v1/structured/files", files={"file": ("choices.csv", source, "text/csv")})
        self.assertEqual(response.status_code, 200, response.text)
        self.task_id = response.json()["task_id"]
        for algorithm in ("aes-128", "sm4", "sha-256", "mask"):
            with self.subTest(algorithm=algorithm):
                response = self.client.post(f"/api/v1/structured/tasks/{self.task_id}/one-click",
                                            json={"algorithm": algorithm})
                self.assertEqual(response.status_code, 200, response.text)
                task = self._wait_for_task()
                self.assertEqual(task["status"], "completed", task.get("error"))
                self.assertEqual({rule["field"] for rule in task["rules"]}, {"phone", "name", "note"})
                self.assertTrue(all(rule["algorithm"] == algorithm for rule in task["rules"]))
                self.assertEqual(all(rule["reversible"] for rule in task["rules"]),
                                 algorithm in {"aes-128", "sm4"})
                after = task["preview"][0]["after"]
                if algorithm in {"aes-128", "sm4"}:
                    self.assertTrue(all(value.startswith(f"{algorithm}:gcm:") for value in after.values()))
                elif algorithm == "sha-256":
                    self.assertTrue(all(value.startswith("sha256:") for value in after.values()))
                else:
                    self.assertEqual(after["phone"], "138****8000")
                    self.assertEqual(after["name"], "**")
                download = self.client.get(f"/api/v1/structured/tasks/{self.task_id}/download")
                self.assertEqual(download.status_code, 200)
                self.assertNotIn("张三", download.text)
        rejected = self.client.post(f"/api/v1/structured/tasks/{self.task_id}/one-click",
                                    json={"algorithm": "not-an-algorithm"})
        self.assertEqual(rejected.status_code, 422)

    def test_one_click_sha_json_and_mask_txt(self):
        for name, source, algorithm, expected in (
            ("sample.json", b'{"person":{"name":"Alice"},"count":4}', "sha-256", "sha256:"),
            ("sample.txt", "地址：北京市朝阳区\n".encode("utf-8"), "mask", "地址：******"),
        ):
            with self.subTest(name=name):
                response = self.client.post("/api/v1/structured/files", files={"file": (name, source)})
                self.assertEqual(response.status_code, 200, response.text)
                self.task_id = response.json()["task_id"]
                response = self.client.post(f"/api/v1/structured/tasks/{self.task_id}/one-click",
                                            json={"algorithm": algorithm})
                self.assertEqual(response.status_code, 200, response.text)
                task = self._wait_for_task()
                self.assertEqual(task["status"], "completed", task.get("error"))
                output = self.client.get(f"/api/v1/structured/tasks/{self.task_id}/download").content.decode("utf-8")
                self.assertIn(expected, output)
                if algorithm == "sha-256":
                    self.assertEqual(json.loads(output)["count"], 4)
                shutil.rmtree(DATA_DIR / self.task_id, ignore_errors=True)
                self.task_id = None

    def test_one_click_ignores_formula_only_xlsx_field(self):
        workbook = Workbook()
        sheet = workbook.active
        sheet.append(["name", "calculated"])
        sheet.append(["Alice", "=LEN(A2)"])
        stream = BytesIO()
        workbook.save(stream)
        response = self.client.post("/api/v1/structured/files", files={"file": ("formula.xlsx", stream.getvalue())})
        self.assertEqual(response.status_code, 200, response.text)
        self.task_id = response.json()["task_id"]
        response = self.client.post(f"/api/v1/structured/tasks/{self.task_id}/one-click",
                                    json={"algorithm": "aes-128"})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual([rule["field"] for rule in response.json()["rules"]], ["name"])
        task = self._wait_for_task()
        self.assertEqual(task["status"], "completed", task.get("error"))
        output = load_workbook(BytesIO(self.client.get(
            f"/api/v1/structured/tasks/{self.task_id}/download").content))
        self.assertTrue(output.active["A2"].value.startswith("aes-128:gcm:"))
        self.assertEqual(output.active["B2"].value, "=LEN(A2)")
        output.close()

    def test_txt_one_click_preserves_labels_empty_lines_crlf_and_bom(self):
        source = ("手机号：13800138000\r\n邮箱=zhangsan@example.com\r\n\r\n"
                  "13800138000\r\n备注：中文内容\r\n").encode("utf-8-sig")
        response = self.client.post("/api/v1/structured/files", files={"file": ("data.txt", source, "text/plain")})
        self.assertEqual(response.status_code, 200, response.text)
        self.task_id = response.json()["task_id"]
        self.assertEqual(set(response.json()["fields"]), {"手机号", "邮箱", "内容", "备注"})
        response = self.client.post(f"/api/v1/structured/tasks/{self.task_id}/one-click", json={})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual({rule["field"] for rule in response.json()["rules"]}, {"手机号", "邮箱", "内容"})
        task = self._wait_for_task()
        self.assertEqual(task["status"], "completed", task.get("error"))
        download = self.client.get(f"/api/v1/structured/tasks/{self.task_id}/download")
        self.assertEqual(download.status_code, 200)
        self.assertIn('filename="data_FPE.txt"', download.headers["content-disposition"])
        self.assertTrue(download.content.startswith(b"\xef\xbb\xbf"))
        lines = download.content.decode("utf-8-sig").splitlines(keepends=True)
        self.assertEqual(len(lines), 5)
        self.assertTrue(all(line.endswith("\r\n") for line in lines))
        self.assertTrue(lines[0].startswith("手机号："))
        self.assertNotIn("13800138000", lines[0])
        self.assertTrue(lines[1].endswith("@example.com\r\n"))
        self.assertEqual(lines[2], "\r\n")
        self.assertEqual(lines[4], "备注：中文内容\r\n")
        self.assertEqual(task["rows_processed"], 5)

    def test_json_one_click_preserves_structure_and_non_string_types(self):
        records = [
            {"phone": "13800138000", "profile": {"email": "zhangsan@example.com"},
             "age": 30, "enabled": True, "note": None, "history": ["13800138000"]},
            {"phone": "13900139000", "profile": {"email": "lisiwang@example.com"},
             "age": 31, "enabled": False, "note": None, "history": []},
        ]
        source = json.dumps(records, ensure_ascii=False).encode("utf-8")
        response = self.client.post("/api/v1/structured/files", files={"file": ("data.json", source, "application/json")})
        self.assertEqual(response.status_code, 200, response.text)
        self.task_id = response.json()["task_id"]
        self.assertEqual(response.json()["fields"], ["phone", "profile.email"])
        response = self.client.post(f"/api/v1/structured/tasks/{self.task_id}/one-click", json={})
        self.assertEqual(response.status_code, 200, response.text)
        task = self._wait_for_task()
        self.assertEqual(task["status"], "completed", task.get("error"))
        download = self.client.get(f"/api/v1/structured/tasks/{self.task_id}/download")
        self.assertEqual(download.status_code, 200)
        self.assertIn('filename="data_FPE.json"', download.headers["content-disposition"])
        output = json.loads(download.content)
        self.assertEqual([row["age"] for row in output], [30, 31])
        self.assertEqual([row["enabled"] for row in output], [True, False])
        self.assertEqual(output[0]["history"], ["13800138000"])
        self.assertEqual(output[0]["note"], None)
        self.assertNotEqual(output[0]["phone"], records[0]["phone"])
        self.assertEqual(len(output[0]["phone"]), 11)
        self.assertTrue(output[0]["profile"]["email"].endswith("@example.com"))
        self.assertNotEqual(output[0]["profile"]["email"], records[0]["profile"]["email"])

    def test_json_single_object_manual_rule_and_invalid_shape(self):
        response = self.client.post(
            "/api/v1/structured/files",
            files={"file": ("single.json", b'{"phone":"13800138000","count":12}', "application/json")},
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.task_id = response.json()["task_id"]
        response = self.client.post(
            f"/api/v1/structured/tasks/{self.task_id}/execute",
            json={"rules": [{"field": "phone", "radix": "10", "tweak": "CBD09280979564", "reversible": True}]},
        )
        self.assertEqual(response.status_code, 200, response.text)
        task = self._wait_for_task()
        self.assertEqual(task["status"], "completed", task.get("error"))
        output = json.loads(self.client.get(f"/api/v1/structured/tasks/{self.task_id}/download").content)
        self.assertEqual(output["count"], 12)
        self.assertNotEqual(output["phone"], "13800138000")

        invalid = self.client.post(
            "/api/v1/structured/files",
            files={"file": ("invalid.json", b'["13800138000"]', "application/json")},
        )
        self.assertEqual(invalid.status_code, 422)

    def test_mixed_algorithms_csv_export_and_decrypt(self):
        source = ("phone,name,email,note,reference\n"
                  "13800138000,张三,zhangsan@example.com,=private,AB-123456\n").encode("utf-8")
        response = self.client.post("/api/v1/structured/files", files={"file": ("mixed.csv", source, "text/csv")})
        self.assertEqual(response.status_code, 200, response.text)
        self.task_id = response.json()["task_id"]
        rules = [
            {"field": "phone", "algorithm": "ff3-1", "radix": "10", "tweak": "CBD09280979564"},
            {"field": "name", "algorithm": "aes-128"},
            {"field": "email", "algorithm": "sm4"},
            {"field": "note", "algorithm": "sha-256"},
            {"field": "reference", "algorithm": "mask", "keep_start": 2, "keep_end": 2, "mask_char": "#"},
        ]
        response = self.client.post(f"/api/v1/structured/tasks/{self.task_id}/execute", json={"rules": rules})
        self.assertEqual(response.status_code, 200, response.text)
        task = self._wait_for_task()
        self.assertEqual(task["status"], "completed", task.get("error"))
        self.assertEqual({rule["algorithm"] for rule in task["rules"]},
                         {"ff3-1", "aes-128", "sm4", "sha-256", "mask"})
        download = self.client.get(f"/api/v1/structured/tasks/{self.task_id}/download")
        self.assertIn("mixed_", download.headers["content-disposition"])
        self.assertNotIn("_FPE.csv", download.headers["content-disposition"])
        output = download.text
        self.assertIn("aes-128:gcm:", output)
        self.assertIn("sm4:gcm:", output)
        self.assertIn("sha256:", output)
        self.assertIn("AB#####56", output)
        self.assertNotIn("=private", output)
        preview = task["preview"][0]
        for field in ("name", "email"):
            rule = next(rule for rule in task["rules"] if rule["field"] == field)
            decrypted = self.client.post("/api/v1/structured/decrypt", json={
                "task_id": self.task_id, "field": field, "key_id": rule["key_id"],
                "algorithm": rule["algorithm"], "value": preview["after"][field],
            })
            self.assertEqual(decrypted.status_code, 200, decrypted.text)
            self.assertEqual(decrypted.json()["value"], preview["before"][field])
            wrong = self.client.post("/api/v1/structured/decrypt", json={
                "task_id": self.task_id, "field": "other", "key_id": rule["key_id"],
                "algorithm": rule["algorithm"], "value": preview["after"][field],
            })
            self.assertEqual(wrong.status_code, 422)
        aes_key = next(rule["key_id"] for rule in task["rules"] if rule["field"] == "name")
        rotated = self.client.post(f"/api/v1/fpe/keys/{aes_key}/rotate")
        self.assertEqual(rotated.status_code, 200, rotated.text)
        stale = self.client.post("/api/v1/structured/decrypt", json={
            "task_id": self.task_id, "field": "name", "key_id": aes_key,
            "algorithm": "aes-128", "value": preview["after"]["name"],
        })
        self.assertEqual(stale.status_code, 422)
        self.assertIsNone(next(rule for rule in task["rules"] if rule["field"] == "note")["key_id"])

    def test_mask_and_hash_json_keep_types_and_irreversible_cipher(self):
        source = json.dumps({"profile": {"name": "张三", "phone": "13800138000"}, "age": 31}).encode()
        response = self.client.post("/api/v1/structured/files", files={"file": ("mixed.json", source, "application/json")})
        self.assertEqual(response.status_code, 200, response.text)
        self.task_id = response.json()["task_id"]
        response = self.client.post(f"/api/v1/structured/tasks/{self.task_id}/execute", json={"rules": [
            {"field": "profile.name", "algorithm": "aes-128", "reversible": False},
            {"field": "profile.phone", "algorithm": "mask", "keep_start": 3, "keep_end": 4},
        ]})
        self.assertEqual(response.status_code, 200, response.text)
        task = self._wait_for_task()
        self.assertEqual(task["status"], "completed", task.get("error"))
        self.assertIsNone(task["rules"][0]["key_id"])
        output = json.loads(self.client.get(f"/api/v1/structured/tasks/{self.task_id}/download").content)
        self.assertTrue(output["profile"]["name"].startswith("aes-128:gcm:"))
        self.assertEqual(output["profile"]["phone"], "138****8000")
        self.assertEqual(output["age"], 31)

    def test_mask_txt_unicode_value(self):
        response = self.client.post("/api/v1/structured/files", files={
            "file": ("note.txt", "地址：北京市朝阳区\n".encode("utf-8"), "text/plain"),
        })
        self.assertEqual(response.status_code, 200, response.text)
        self.task_id = response.json()["task_id"]
        response = self.client.post(f"/api/v1/structured/tasks/{self.task_id}/execute", json={"rules": [
            {"field": "地址", "algorithm": "mask", "keep_start": 2, "keep_end": 1},
        ]})
        self.assertEqual(response.status_code, 200, response.text)
        task = self._wait_for_task()
        self.assertEqual(task["status"], "completed", task.get("error"))
        self.assertEqual(self.client.get(f"/api/v1/structured/tasks/{self.task_id}/download").text,
                         "地址：北京***区\n")

    def test_ai_plan_builds_example_rules_and_waits_for_confirmation(self):
        source = (
            "姓名,电话,地址,身份证\n"
            "张三,13800138000,北京市朝阳区建国路,11010519900101123X\n"
        ).encode("utf-8")
        response = self.client.post(
            "/api/v1/structured/files", files={"file": ("客户表.csv", source, "text/csv")}
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.task_id = response.json()["task_id"]

        response = self.client.post(
            f"/api/v1/structured/tasks/{self.task_id}/ai-plan",
            json={"prompt": "把客户表里的姓名、电话和地址脱敏，身份证保留后四位"},
        )
        self.assertEqual(response.status_code, 200, response.text)
        plan = response.json()
        self.assertTrue(plan["requires_confirmation"])
        self.assertEqual(plan["engine"], "local-intent-v1")
        self.assertEqual(plan["export"]["file_name"], "客户表_脱敏.csv")
        rules = {rule["field"]: rule for rule in plan["rules"]}
        self.assertEqual(set(rules), {"姓名", "电话", "地址", "身份证"})
        self.assertEqual((rules["姓名"]["keep_start"], rules["姓名"]["keep_end"]), (1, 0))
        self.assertEqual((rules["电话"]["keep_start"], rules["电话"]["keep_end"]), (3, 4))
        self.assertEqual((rules["地址"]["keep_start"], rules["地址"]["keep_end"]), (3, 0))
        self.assertEqual((rules["身份证"]["keep_start"], rules["身份证"]["keep_end"]), (0, 4))

        draft = self.client.get(f"/api/v1/structured/tasks/{self.task_id}").json()
        self.assertEqual(draft["status"], "draft")
        self.assertEqual(draft["rules"], [])

        response = self.client.post(
            f"/api/v1/structured/tasks/{self.task_id}/execute", json={"rules": plan["rules"]}
        )
        self.assertEqual(response.status_code, 200, response.text)
        task = self._wait_for_task()
        self.assertEqual(task["status"], "completed", task.get("error"))
        output = self.client.get(f"/api/v1/structured/tasks/{self.task_id}/download").content.decode("utf-8-sig")
        self.assertIn("张*", output)
        self.assertIn("138****8000", output)
        self.assertIn("**************123X", output)
        self.assertNotIn("北京市朝阳区建国路", output)

    def test_ai_plan_supports_field_specific_algorithms_and_rejects_unknown_fields(self):
        source = "phone,email\n13800138000,zhangsan@example.com\n".encode("utf-8")
        response = self.client.post(
            "/api/v1/structured/files", files={"file": ("contacts.csv", source, "text/csv")}
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.task_id = response.json()["task_id"]
        response = self.client.post(
            f"/api/v1/structured/tasks/{self.task_id}/ai-plan",
            json={"prompt": "手机号使用保格式加密，邮箱使用不可逆哈希"},
        )
        self.assertEqual(response.status_code, 200, response.text)
        rules = {rule["field"]: rule for rule in response.json()["rules"]}
        self.assertEqual(rules["phone"]["algorithm"], "ff3-1")
        self.assertTrue(rules["phone"]["reversible"])
        self.assertEqual(rules["email"]["algorithm"], "sha-256")

        rejected = self.client.post(
            f"/api/v1/structured/tasks/{self.task_id}/ai-plan",
            json={"prompt": "把护照号码脱敏"},
        )
        self.assertEqual(rejected.status_code, 422)
        self.assertIn("没有从要求中匹配到可处理字段", rejected.json()["detail"])

    def test_mysql_streaming_source_executes_without_persisting_plain_password(self):
        with patch("app.structured._mysql_connect", return_value=FakeMySQLConnection()):
            response = self.client.post(
                "/api/v1/structured/mysql",
                json={
                    "host": "127.0.0.1", "port": 3306, "user": "tester", "password": "not-stored-in-plain",
                    "database": "privacy", "table": "customers",
                },
            )
            self.assertEqual(response.status_code, 200, response.text)
            task = response.json()
            self.task_id = task["task_id"]
            self.assertNotIn("password", task["source"]["mysql"])
            stored = (DATA_DIR / self.task_id / "structured.json").read_text(encoding="utf-8")
            self.assertNotIn("not-stored-in-plain", stored)
            response = self.client.post(
                f"/api/v1/structured/tasks/{self.task_id}/execute",
                json={"rules": [{"field": "phone", "radix": "10", "tweak": "CBD09280979564", "reversible": False}]},
            )
            self.assertEqual(response.status_code, 200, response.text)
            for _ in range(100):
                task = self.client.get(f"/api/v1/structured/tasks/{self.task_id}").json()
                if task["status"] in {"completed", "failed"}:
                    break
                time.sleep(0.05)
            self.assertEqual(task["status"], "completed", task.get("error"))
            self.assertEqual(task["rows_processed"], 2)
            exported = self.client.get(f"/api/v1/structured/tasks/{self.task_id}/download").text
            self.assertNotIn("13800138000", exported)
            response = self.client.post(f"/api/v1/structured/tasks/{self.task_id}/one-click",
                                        json={"algorithm": "sm4"})
            self.assertEqual(response.status_code, 200, response.text)
            task = self._wait_for_task()
            self.assertEqual(task["status"], "completed", task.get("error"))
            self.assertEqual({rule["field"] for rule in task["rules"]}, {"phone", "email"})
            self.assertIn("sm4:gcm:", self.client.get(
                f"/api/v1/structured/tasks/{self.task_id}/download").text)


if __name__ == "__main__":
    unittest.main()
