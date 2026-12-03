from __future__ import annotations

import re
import threading
from functools import lru_cache
from typing import Any

from .config import NER_MODEL
from .lexicon import LexiconPolicy, overlaps
from .models import Entity, ParsedDocument, TextBlock


LABELS = {
    "PHONE": "手机号",
    "ID_CARD": "身份证",
    "BANK_CARD": "银行卡",
    "EMAIL": "邮箱",
    "NAME": "姓名",
    "ADDRESS": "地址",
    "BLACKLIST": "黑名单词",
}

PATTERNS = {
    "PHONE": re.compile(r"(?<!\d)(?:\+?86[- ]?)?1[3-9]\d{9}(?!\d)"),
    "ID_CARD": re.compile(r"(?<![0-9A-Za-z])\d{6}(?:18|19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{3}[0-9Xx](?![0-9A-Za-z])"),
    "BANK_CARD": re.compile(r"(?<!\d)(?:\d[ -]?){15,18}\d(?!\d)"),
    "EMAIL": re.compile(r"(?<![\w.-])[\w.+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}(?![\w.-])"),
}

NAME_HINT = re.compile(
    r"(?:姓名|联系人|收件人|客户|申请人)[：:\s]+([\u4e00-\u9fff·]{2,8}?)(?=\s|手机|手机号|电话|地址|住址|身份证|邮箱|[,，;；]|$)"
)
ADDRESS_HINT = re.compile(
    r"(?:地址|住址|联系地址|收件地址)[：:\s]*([\u4e00-\u9fffA-Za-z0-9\-]{6,}(?:省|市|区|县|镇|乡|街道|路|号|室|栋)[\u4e00-\u9fffA-Za-z0-9\-号室栋单元]*)"
)


class EntityDetector:
    def __init__(self) -> None:
        self._ner: Any = None
        self._ner_lock = threading.Lock()
        self.ner_available = False
        self.ner_error: str | None = None

    def _load_ner(self) -> None:
        if self._ner is not None or self.ner_error:
            return
        with self._ner_lock:
            if self._ner is not None or self.ner_error:
                return
            try:
                from huggingface_hub import snapshot_download
                from transformers import pipeline

                try:
                    model_source = snapshot_download(NER_MODEL, local_files_only=True)
                except Exception:
                    model_source = NER_MODEL
                self._ner = pipeline("token-classification", model=model_source, aggregation_strategy="simple")
                self.ner_available = True
            except Exception as exc:
                detail = str(exc).splitlines()[0][:180]
                self.ner_error = f"NER 未启用：{exc.__class__.__name__}（{detail}）"

    def detect_block(self, block: TextBlock, use_ner: bool = True, policy: LexiconPolicy | None = None) -> list[Entity]:
        found: list[Entity] = []
        whites = policy.white_spans(block.text) if policy else []
        partial_ocr = bool(whites) and block.source == "ocr"
        for entity_type, pattern in PATTERNS.items():
            for match in pattern.finditer(block.text):
                found.append(self._entity(entity_type, match.group(), match.start(), match.end(), block, "regex", 0.99, partial_ocr))
        for entity_type, pattern in (("NAME", NAME_HINT), ("ADDRESS", ADDRESS_HINT)):
            for match in pattern.finditer(block.text):
                start, end = match.span(1)
                found.append(self._entity(entity_type, match.group(1), start, end, block, "heuristic", 0.82, partial_ocr))
        if use_ner:
            self._load_ner()
            if self._ner:
                try:
                    for item in self._ner(block.text):
                        label = str(item.get("entity_group", item.get("entity", ""))).upper()
                        entity_type = "NAME" if any(token in label for token in ("PER", "PERSON", "NAME")) else None
                        if any(token in label for token in ("LOC", "ADDRESS")):
                            entity_type = "ADDRESS"
                        if entity_type:
                            start, end = int(item["start"]), int(item["end"])
                            found.append(self._entity(entity_type, block.text[start:end], start, end, block, "ner", float(item.get("score", 0.7)), partial_ocr))
                except Exception:
                    pass
        if policy:
            for start, end in policy.black_spans(block.text, whites):
                found.append(self._entity("BLACKLIST", block.text[start:end], start, end, block, "blacklist", 1.0, partial_ocr))
            found = [entity for entity in found if not overlaps((entity.start, entity.end), whites)]
        return self._deduplicate(found)

    def detect_document(self, document: ParsedDocument, policy: LexiconPolicy | None = None) -> list[Entity]:
        entities: list[Entity] = []
        for block in document.blocks:
            entities.extend(self.detect_block(block, policy=policy))
        return entities

    @staticmethod
    def _entity(entity_type: str, text: str, start: int, end: int, block: TextBlock, source: str, confidence: float,
                partial_ocr: bool = False) -> Entity:
        bbox = None
        if block.bbox and block.text:
            x0, y0, x1, y1 = block.bbox
            if block.source == "ocr" and not partial_ocr:
                # OCR text drops or normalizes whitespace, so character-ratio
                # sub-boxes can expose glyphs. Mask the full detected line.
                bbox = block.bbox
            else:
                width = x1 - x0
                bbox = (x0 + width * start / len(block.text), y0, x0 + width * end / len(block.text), y1)
        return Entity(entity_type, text, block.id, start, end, source, block.page, bbox, confidence)

    @staticmethod
    def _deduplicate(entities: list[Entity]) -> list[Entity]:
        entities.sort(key=lambda item: (item.source != "blacklist", item.start, -(item.end - item.start), -item.confidence))
        result: list[Entity] = []
        for entity in entities:
            if any(entity.start < saved.end and entity.end > saved.start for saved in result):
                continue
            result.append(entity)
        return sorted(result, key=lambda item: item.start)


@lru_cache(maxsize=1)
def get_detector() -> EntityDetector:
    return EntityDetector()
