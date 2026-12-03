from __future__ import annotations

from functools import lru_cache
from typing import Any

import numpy as np

from .config import MODEL_DIR  # Initializes project-local model caches.
from .models import TextBlock


class OCREngine:
    def __init__(self) -> None:
        self.available = False
        self.error: str | None = None
        self._engine: Any = None
        try:
            from paddleocr import PaddleOCR

            self._engine = PaddleOCR(use_angle_cls=True, lang="ch", show_log=False)
            self.available = True
        except Exception as exc:  # Optional heavyweight dependency.
            self.error = f"PaddleOCR 未启用：{exc.__class__.__name__}"

    def extract(self, image: Any, prefix: str, page: int = 1) -> list[TextBlock]:
        if not self.available:
            return []
        result = self._engine.ocr(np.asarray(image.convert("RGB")), cls=True)
        lines = result[0] if result and isinstance(result[0], list) else result
        blocks: list[TextBlock] = []
        for index, line in enumerate(lines or []):
            if not line or len(line) < 2:
                continue
            box, payload = line[0], line[1]
            text, confidence = payload[0], float(payload[1])
            xs = [float(point[0]) for point in box]
            ys = [float(point[1]) for point in box]
            bbox = (min(xs), min(ys), max(xs), max(ys))
            vertical_group = int(min(ys) // 120)
            blocks.append(
                TextBlock(
                    id=f"{prefix}:{index}",
                    text=text,
                    source="ocr",
                    page=page,
                    bbox=bbox,
                    scope_id=f"page:{page}:region:{vertical_group}",
                    confidence=confidence,
                )
            )
        return blocks


@lru_cache(maxsize=1)
def get_ocr() -> OCREngine:
    return OCREngine()
