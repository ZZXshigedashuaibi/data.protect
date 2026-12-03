from __future__ import annotations

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
# Desktop deployments keep private files outside the application directory.
# With no overrides, the existing web deployment retains its original layout.
APP_DATA_ROOT = Path(os.getenv("SHUNIYUN_HOME", str(BASE_DIR / "data"))).resolve()
DATA_DIR = APP_DATA_ROOT / "jobs"
KEYSTORE_DIR = APP_DATA_ROOT / "keystore"
MODEL_DIR = Path(os.getenv("SHUNIYUN_MODEL_DIR", str(BASE_DIR / "data" / "models"))).resolve()
STATIC_DIR = BASE_DIR / "static"
MAX_FILE_SIZE = int(os.getenv("MAX_FILE_SIZE", str(25 * 1024 * 1024)))
NER_MODEL = os.getenv("NER_MODEL", "shibing624/bert4ner-base-chinese")
ALLOWED_EXTENSIONS = {".docx", ".pdf", ".png", ".jpg", ".jpeg"}
STRUCTURED_EXTENSIONS = {".xlsx", ".csv", ".txt", ".json"}

MODEL_DIR.mkdir(parents=True, exist_ok=True)
os.environ.setdefault("PADDLE_OCR_BASE_DIR", str(MODEL_DIR / "paddleocr"))
os.environ.setdefault("HF_HOME", str(MODEL_DIR / "huggingface"))
os.environ.setdefault("TORCH_HOME", str(MODEL_DIR / "torch"))
