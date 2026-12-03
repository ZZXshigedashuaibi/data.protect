from __future__ import annotations

from pathlib import Path

from .models import ParsedDocument, TextBlock
from .ocr import get_ocr


def _docx_blocks(path: Path) -> ParsedDocument:
    from docx import Document

    document = Document(path)
    blocks: list[TextBlock] = []
    for index, paragraph in enumerate(document.paragraphs):
        if paragraph.text.strip():
            blocks.append(TextBlock(f"p:{index}", paragraph.text, "docx", scope_id=f"p:{index}"))
    for table_index, table in enumerate(document.tables):
        for row_index, row in enumerate(table.rows):
            for cell_index, cell in enumerate(row.cells):
                for paragraph_index, paragraph in enumerate(cell.paragraphs):
                    text = paragraph.text
                    if text.strip():
                        block_id = f"t:{table_index}:{row_index}:{cell_index}:{paragraph_index}"
                        blocks.append(TextBlock(block_id, text, "docx", scope_id=f"table:{table_index}:row:{row_index}"))
    return ParsedDocument(path, "docx", blocks)


def _pdf_blocks(path: Path) -> ParsedDocument:
    import pdfplumber

    blocks: list[TextBlock] = []
    warnings: list[str] = []
    with pdfplumber.open(path) as pdf:
        page_count = len(pdf.pages)
        for page_number, page in enumerate(pdf.pages, start=1):
            words = page.extract_words(use_text_flow=True, keep_blank_chars=False) or []
            lines: dict[int, list[dict]] = {}
            for word in words:
                line_key = round(float(word["top"]) / 5)
                lines.setdefault(line_key, []).append(word)
            for line_index, (_, line_words) in enumerate(sorted(lines.items())):
                line_words.sort(key=lambda word: float(word["x0"]))
                text = "".join(str(word["text"]) for word in line_words)
                if not text.strip():
                    continue
                x0 = min(float(word["x0"]) for word in line_words)
                top = min(float(word["top"]) for word in line_words)
                x1 = max(float(word["x1"]) for word in line_words)
                bottom = max(float(word["bottom"]) for word in line_words)
                blocks.append(
                    TextBlock(
                        id=f"pdf:{page_number}:{line_index}",
                        text=text,
                        source="pdf_text",
                        page=page_number,
                        bbox=(x0, top, x1, bottom),
                        scope_id=f"page:{page_number}:region:{int(top // 85)}",
                    )
                )
            if not words:
                try:
                    import pymupdf
                    from PIL import Image

                    pdf_doc = pymupdf.open(path)
                    pix = pdf_doc[page_number - 1].get_pixmap(matrix=pymupdf.Matrix(2, 2), alpha=False)
                    image = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
                    page_blocks = get_ocr().extract(image, f"ocrpdf:{page_number}", page_number)
                    # OCR coordinates were produced at 2x scale; normalize to PDF points.
                    for block in page_blocks:
                        if block.bbox:
                            block.bbox = tuple(value / 2 for value in block.bbox)  # type: ignore[assignment]
                    blocks.extend(page_blocks)
                    pdf_doc.close()
                    if not page_blocks:
                        warnings.append(f"第 {page_number} 页无原生文本，且 OCR 未启用或未识别到文字。")
                except Exception:
                    warnings.append(f"第 {page_number} 页无原生文本，扫描页需要启用图像文字识别。")
    return ParsedDocument(path, "pdf", blocks, page_count, warnings)


def _image_blocks(path: Path) -> ParsedDocument:
    from PIL import Image

    image = Image.open(path)
    blocks = get_ocr().extract(image, "image", 1)
    warnings = [] if blocks else ["图片 OCR 未启用或未识别到文字，当前未发现可处理文本。"]
    return ParsedDocument(path, "image", blocks, 1, warnings)


def parse_document(path: Path) -> ParsedDocument:
    suffix = path.suffix.lower()
    if suffix == ".docx":
        return _docx_blocks(path)
    if suffix == ".pdf":
        return _pdf_blocks(path)
    if suffix in {".png", ".jpg", ".jpeg"}:
        return _image_blocks(path)
    raise ValueError(f"不支持的文件类型：{suffix}")
