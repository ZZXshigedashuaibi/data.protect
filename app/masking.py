from __future__ import annotations

import io
import shutil
import zipfile
from pathlib import Path

from .detector import get_detector
from .lexicon import LexiconPolicy
from .models import Entity, ParsedDocument
from .ocr import get_ocr


def masked_value(entity: Entity) -> str:
    text = entity.text
    if entity.type == "PHONE" and len(text) >= 11:
        return text[:3] + "*" * (len(text) - 7) + text[-4:]
    if entity.type == "ID_CARD" and len(text) >= 10:
        return text[:6] + "*" * (len(text) - 10) + text[-4:]
    if entity.type == "BANK_CARD" and len(text) >= 8:
        return text[:4] + "*" * (len(text) - 8) + text[-4:]
    if entity.type == "EMAIL" and "@" in text:
        local, domain = text.split("@", 1)
        return local[:1] + "***@" + domain
    if entity.type == "NAME":
        return text[:1] + "*" * max(1, len(text) - 1)
    if entity.type == "ADDRESS":
        keep = min(6, max(2, len(text) // 3))
        return text[:keep] + "*" * max(3, len(text) - keep)
    return "*" * max(3, len(text))


def replace_text(text: str, entities: list[Entity]) -> str:
    for entity in sorted(entities, key=lambda item: item.start, reverse=True):
        text = text[: entity.start] + masked_value(entity) + text[entity.end :]
    return text


def _mask_docx(document: ParsedDocument, entities: list[Entity], output: Path, policy: LexiconPolicy | None) -> None:
    from docx import Document

    doc = Document(document.path)
    by_block: dict[str, list[Entity]] = {}
    for entity in entities:
        by_block.setdefault(entity.block_id, []).append(entity)

    for index, paragraph in enumerate(doc.paragraphs):
        block_entities = by_block.get(f"p:{index}", [])
        if block_entities:
            paragraph.text = replace_text(paragraph.text, block_entities)
    for table_index, table in enumerate(doc.tables):
        for row_index, row in enumerate(table.rows):
            for cell_index, cell in enumerate(row.cells):
                for paragraph_index, paragraph in enumerate(cell.paragraphs):
                    block_id = f"t:{table_index}:{row_index}:{cell_index}:{paragraph_index}"
                    block_entities = by_block.get(block_id, [])
                    if block_entities:
                        paragraph.text = replace_text(paragraph.text, block_entities)
    doc.save(output)
    _mask_docx_images(output, policy)


def _mask_docx_images(path: Path, policy: LexiconPolicy | None) -> None:
    ocr = get_ocr()
    if not ocr.available:
        return
    from PIL import Image, ImageDraw

    temp = path.with_suffix(".tmp.docx")
    with zipfile.ZipFile(path, "r") as source, zipfile.ZipFile(temp, "w", zipfile.ZIP_DEFLATED) as target:
        for item in source.infolist():
            data = source.read(item.filename)
            if item.filename.startswith("word/media/"):
                try:
                    image = Image.open(io.BytesIO(data)).convert("RGB")
                    blocks = ocr.extract(image, "embedded")
                    draw = ImageDraw.Draw(image)
                    for block in blocks:
                        for entity in get_detector().detect_block(block, policy=policy):
                            if entity.bbox:
                                bbox = block.bbox if entity.bbox == block.bbox else entity.bbox
                                draw.rectangle(_expanded_bbox(bbox, image.width, image.height) if bbox == block.bbox else bbox, fill="black")
                    buffer = io.BytesIO()
                    image.save(buffer, format=Image.open(io.BytesIO(data)).format or "PNG")
                    data = buffer.getvalue()
                except Exception:
                    pass
            target.writestr(item, data)
    shutil.move(temp, path)


def _mask_pdf(document: ParsedDocument, entities: list[Entity], output: Path) -> None:
    import pymupdf

    pdf = pymupdf.open(document.path)
    for entity in entities:
        if not entity.page or not entity.bbox:
            continue
        page = pdf[entity.page - 1]
        bbox = entity.bbox
        if entity.block_id.startswith("ocrpdf:") and any(block.id == entity.block_id and block.bbox == bbox for block in document.blocks):
            bbox = _expanded_bbox(bbox, page.rect.width, page.rect.height)
        rect = pymupdf.Rect(*bbox)
        page.add_redact_annot(rect, fill=(0, 0, 0))
    for page in pdf:
        page.apply_redactions()
    pdf.save(output, garbage=4, deflate=True)
    pdf.close()


def _mask_image(document: ParsedDocument, entities: list[Entity], output: Path) -> None:
    from PIL import Image, ImageDraw

    image = Image.open(document.path).convert("RGB")
    draw = ImageDraw.Draw(image)
    for entity in entities:
        if entity.bbox:
            block = next((item for item in document.blocks if item.id == entity.block_id), None)
            bbox = (_expanded_bbox(entity.bbox, image.width, image.height)
                    if block and block.bbox == entity.bbox else entity.bbox)
            draw.rectangle(bbox, fill="black")
    image.save(output)


def _expanded_bbox(
    bbox: tuple[float, float, float, float], width: float, height: float
) -> tuple[float, float, float, float]:
    x0, y0, x1, y1 = bbox
    vertical_padding = max(4.0, (y1 - y0) * 0.22)
    horizontal_padding = max(3.0, (y1 - y0) * 0.08)
    return (
        max(0.0, x0 - horizontal_padding),
        max(0.0, y0 - vertical_padding),
        min(width, x1 + horizontal_padding),
        min(height, y1 + vertical_padding),
    )


def mask_document(document: ParsedDocument, entities: list[Entity], output: Path,
                  policy: LexiconPolicy | None = None) -> None:
    if document.kind == "docx":
        _mask_docx(document, entities, output, policy)
    elif document.kind == "pdf":
        _mask_pdf(document, entities, output)
    else:
        _mask_image(document, entities, output)
