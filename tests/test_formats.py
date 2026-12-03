from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import pymupdf
from PIL import Image

from app.detector import EntityDetector
from app.masking import mask_document
from app.models import Entity, ParsedDocument, TextBlock
from app.parsers import parse_document


class FormatTests(unittest.TestCase):
    def test_native_pdf_text_is_detected_and_redacted(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "source.pdf"
            output = Path(folder) / "masked.pdf"
            pdf = pymupdf.open()
            page = pdf.new_page()
            page.insert_text((72, 72), "Phone: 13800138000 Email: demo@example.com")
            pdf.save(source)
            pdf.close()

            document = parse_document(source)
            entities = EntityDetector().detect_document(document)
            self.assertEqual({entity.type for entity in entities}, {"PHONE", "EMAIL"})
            mask_document(document, entities, output)

            masked_pdf = pymupdf.open(output)
            text = "".join(page.get_text() for page in masked_pdf)
            masked_pdf.close()
            self.assertNotIn("13800138000", text)
            self.assertNotIn("demo@example.com", text)

    def test_image_bbox_is_filled_black(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "source.png"
            output = Path(folder) / "masked.png"
            Image.new("RGB", (120, 60), "white").save(source)
            block = TextBlock("image:0", "13800138000", "ocr", page=1, bbox=(20, 15, 100, 40))
            document = ParsedDocument(source, "image", [block])
            entity = Entity("PHONE", block.text, block.id, 0, len(block.text), "regex", 1, block.bbox)
            mask_document(document, [entity], output)

            image = Image.open(output)
            self.assertEqual(image.getpixel((50, 25)), (0, 0, 0))
            self.assertEqual(image.getpixel((18, 12)), (0, 0, 0))
            self.assertEqual(image.getpixel((5, 5)), (255, 255, 255))


if __name__ == "__main__":
    unittest.main()
