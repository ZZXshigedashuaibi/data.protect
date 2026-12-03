from pathlib import Path
import unittest

from app.detector import EntityDetector
from app.masking import masked_value, replace_text
from app.models import Entity, ParsedDocument, TextBlock
from app.risk import assess_risk


class CoreTests(unittest.TestCase):
    def test_structured_detection_and_masking(self):
        block = TextBlock("p:0", "姓名：张三，手机：13800138000，邮箱：zhang@example.com", "docx", scope_id="p:0")
        entities = EntityDetector().detect_block(block, use_ner=False)
        self.assertEqual({entity.type for entity in entities}, {"NAME", "PHONE", "EMAIL"})
        masked = replace_text(block.text, entities)
        self.assertIn("138****8000", masked)
        self.assertIn("张*", masked)
        self.assertIn("z***@example.com", masked)

    def test_context_combination_is_high_risk(self):
        block = TextBlock("p:0", "姓名：张三 手机：13800138000 地址：上海市浦东新区世纪大道100号", "docx", scope_id="p:0")
        document = ParsedDocument(Path("demo.docx"), "docx", [block])
        entities = EntityDetector().detect_block(block, use_ner=False)
        assessment = assess_risk(document, entities)
        self.assertEqual(assessment.level, "high")
        self.assertEqual(assessment.items[0].score, 90)

    def test_id_card_is_medium_risk_and_partially_masked(self):
        block = TextBlock("p:0", "身份证：110105199001011234", "docx", scope_id="p:0")
        document = ParsedDocument(Path("demo.docx"), "docx", [block])
        entities = EntityDetector().detect_block(block, use_ner=False)
        assessment = assess_risk(document, entities)
        self.assertEqual(assessment.items[0].level, "medium")
        self.assertEqual(masked_value(entities[0]), "110105********1234")

    def test_name_hint_does_not_match_heading(self):
        block = TextBlock("p:0", "客户外发资料", "docx", scope_id="p:0")
        entities = EntityDetector().detect_block(block, use_ner=False)
        self.assertEqual(entities, [])

    def test_name_stops_at_next_ocr_field_without_spaces(self):
        block = TextBlock("ocr:0", "姓名：张三手机：13800138000", "ocr", bbox=(10, 20, 300, 60), scope_id="region:0")
        entities = EntityDetector().detect_block(block, use_ner=False)
        names = [entity.text for entity in entities if entity.type == "NAME"]
        self.assertEqual(names, ["张三"])
        self.assertTrue(all(entity.bbox == block.bbox for entity in entities))


if __name__ == "__main__":
    unittest.main()
