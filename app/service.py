from __future__ import annotations

import json
import uuid
from datetime import datetime
from pathlib import Path

from .config import DATA_DIR
from .detector import LABELS, get_detector
from .lexicon import LexiconPolicy, load_lexicon
from .masking import mask_document, masked_value
from .models import serialize
from .parsers import parse_document
from .report import generate_report
from .risk import assess_risk


def process_file(input_path: Path, original_name: str, policy: LexiconPolicy | None = None) -> dict:
    document = parse_document(input_path)
    policy = policy if policy is not None else LexiconPolicy(load_lexicon())
    entities = get_detector().detect_document(document, policy)
    if policy.whitelist and any(policy.white_spans(block.text) and any(entity.block_id == block.id for entity in entities)
                                for block in document.blocks if block.source == "ocr"):
        document.warnings.append("OCR 同行包含白名单和敏感信息：按字符位置局部打码，建议人工核对边界。")
    assessment = assess_risk(document, entities)
    suffix = input_path.suffix.lower()
    masked_name = f"{Path(original_name).stem}_脱敏{suffix}"
    output_path = input_path.parent / masked_name
    mask_document(document, entities, output_path, policy)
    report_path = input_path.parent / f"{Path(original_name).stem}_风险报告.html"
    generate_report(report_path, document, entities, assessment, original_name)
    blocks = {block.id: block for block in document.blocks}
    result = {
        "job_id": input_path.parent.name,
        "status": "completed",
        "file": {"name": original_name, "size": input_path.stat().st_size, "kind": document.kind, "pages": document.page_count},
        "risk": serialize(assessment),
        "entities": [
            {
                **serialize(entity),
                "label": LABELS.get(entity.type, entity.type),
                "masked": masked_value(entity),
                "context": blocks.get(entity.block_id).text[:160] if blocks.get(entity.block_id) else "",
            }
            for entity in entities
        ],
        "warnings": document.warnings,
        "downloads": {
            "masked": f"/api/v1/jobs/{input_path.parent.name}/download?kind=masked",
            "report": f"/api/v1/jobs/{input_path.parent.name}/download?kind=report",
        },
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "paths": {"masked": masked_name, "report": report_path.name},
    }
    (input_path.parent / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return _public_result(result)


def create_job(original_name: str) -> tuple[str, Path]:
    job_id = uuid.uuid4().hex
    job_dir = DATA_DIR / job_id
    job_dir.mkdir(parents=True, exist_ok=False)
    safe_name = Path(original_name).name
    return job_id, job_dir / f"source{Path(safe_name).suffix.lower()}"


def load_job(job_id: str) -> dict:
    result_path = DATA_DIR / job_id / "result.json"
    if not result_path.exists():
        raise FileNotFoundError(job_id)
    return json.loads(result_path.read_text(encoding="utf-8"))


def _public_result(result: dict) -> dict:
    return {key: value for key, value in result.items() if key != "paths"}
