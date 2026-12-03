from __future__ import annotations

import json
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from app.detector import get_detector
from app.models import ParsedDocument
from app.ocr import get_ocr
from app.risk import assess_risk


def main() -> None:
    font_path = Path("C:/Windows/Fonts/msyh.ttc")
    if not font_path.exists():
        raise RuntimeError("未找到微软雅黑字体，无法生成中文 OCR 验证图片")

    image = Image.new("RGB", (1900, 150), "white")
    draw = ImageDraw.Draw(image)
    font = ImageFont.truetype(str(font_path), 42)
    line = "姓名：张三  手机：13800138000  地址：上海市浦东新区世纪大道100号"
    draw.text((35, 38), line, font=font, fill="black")

    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "ocr-verification.png"
        image.save(path)
        ocr = get_ocr()
        if not ocr.available:
            raise RuntimeError(ocr.error or "OCR 不可用")
        blocks = ocr.extract(image, "verify")
        document = ParsedDocument(path, "image", blocks)
        entities = get_detector().detect_document(document)
        risk = assess_risk(document, entities)

    result = {
        "ocr_blocks": [block.text for block in blocks],
        "entities": [{"type": item.type, "text": item.text} for item in entities],
        "risk_level": risk.level,
        "risk_score": risk.score,
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))
    entity_types = {item.type for item in entities}
    if not {"NAME", "PHONE", "ADDRESS"} <= entity_types:
        raise RuntimeError(f"OCR 实体覆盖不足：{sorted(entity_types)}")
    if risk.level != "high":
        raise RuntimeError(f"上下文风险评级不符合预期：{risk.level}")


if __name__ == "__main__":
    main()
