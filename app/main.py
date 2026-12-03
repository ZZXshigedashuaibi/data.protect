from __future__ import annotations

import json
import shutil
import re
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .algorithms import ENCRYPTION_ALGORITHMS, SUPPORTED_ALGORITHMS, TransformError, decrypt_authenticated
from .ai_planner import AIPlanError, build_ai_plan
from .batch import BATCH_DIR, create_batch, load_batch, public_batch
from .config import ALLOWED_EXTENSIONS, DATA_DIR, MAX_FILE_SIZE, STATIC_DIR, STRUCTURED_EXTENSIONS
from .detector import get_detector
from .fpe import FF31FormatCipher, FPEError
from .keystore import KeyStoreError, get_keystore
from .lexicon import LexiconError, add_terms, delete_term, load_lexicon, replace_lexicon
from .ocr import get_ocr
from .service import _public_result, create_job, load_job, process_file
from .structured import (
    StructuredTaskError,
    create_file_task,
    create_mysql_task,
    load_structured_task,
    output_path,
    public_task,
    rebind_task_key,
    start_one_click_task,
    start_task,
)


class FieldRule(BaseModel):
    field: str
    algorithm: str = "ff3-1"
    radix: str = "auto"
    tweak: str | None = None
    reversible: bool = True
    key_id: str | None = None
    keep_start: int = 0
    keep_end: int = 0
    mask_char: str = "*"


class ExecuteRequest(BaseModel):
    rules: list[FieldRule]


class OneClickRequest(BaseModel):
    algorithm: str = "ff3-1"


class AIPlanRequest(BaseModel):
    prompt: str = Field(min_length=1, max_length=1000)


class MySQLRequest(BaseModel):
    host: str
    port: int = Field(default=3306, ge=1, le=65535)
    user: str
    password: str
    database: str
    table: str


class KeyRequest(BaseModel):
    task_id: str
    field: str


class DecryptRequest(BaseModel):
    task_id: str
    field: str
    key_id: str
    tweak: str
    radix: str = "auto"
    value: str
    integrity_tag: str


class StructuredDecryptRequest(BaseModel):
    task_id: str
    field: str
    key_id: str
    algorithm: str
    value: str


class LexiconTermRequest(BaseModel):
    term: str


@asynccontextmanager
async def lifespan(_: FastAPI):
    # On Windows, PyTorch must load before PaddlePaddle to avoid a shared-DLL
    # collision (torch/lib/shm.dll). Both engines remain optional and degrade
    # independently when their dependencies or model assets are unavailable.
    get_detector()._load_ner()
    get_ocr()
    yield


app = FastAPI(title="数匿云文档隐私处理", version="1.0.0", lifespan=lifespan)
DATA_DIR.mkdir(parents=True, exist_ok=True)


@app.get("/api/v1/lexicon")
def get_lexicon() -> dict:
    return load_lexicon()


@app.post("/api/v1/lexicon/{kind}")
def create_lexicon_term(kind: str, request: LexiconTermRequest) -> dict:
    try:
        return add_terms(kind, [request.term])
    except LexiconError as exc:
        raise HTTPException(422, str(exc)) from exc


@app.delete("/api/v1/lexicon/{kind}")
def remove_lexicon_term(kind: str, term: str) -> dict:
    try:
        return delete_term(kind, term)
    except LexiconError as exc:
        raise HTTPException(422, str(exc)) from exc


@app.post("/api/v1/lexicon/blacklist/import")
async def import_blacklist_txt(file: UploadFile = File(...)) -> dict:
    if Path(file.filename or "").suffix.lower() != ".txt":
        raise HTTPException(415, "请选择 TXT 词库文件")
    content = await file.read(1024 * 1024 + 1)
    if len(content) > 1024 * 1024:
        raise HTTPException(413, "词库 TXT 不能超过 1 MB")
    try:
        terms = [line.strip() for line in content.decode("utf-8-sig").splitlines() if line.strip()]
        return add_terms("blacklist", terms)
    except (UnicodeError, LexiconError) as exc:
        raise HTTPException(422, str(exc)) from exc


@app.get("/api/v1/lexicon/export")
def export_lexicon() -> Response:
    data = load_lexicon()
    return Response(
        json.dumps(data, ensure_ascii=False, indent=2), media_type="application/json; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="privacy-lexicon.json"'},
    )


@app.put("/api/v1/lexicon")
def restore_lexicon(payload: dict) -> dict:
    try:
        return replace_lexicon(payload)
    except LexiconError as exc:
        raise HTTPException(422, str(exc)) from exc


@app.get("/api/v1/capabilities")
def capabilities() -> dict:
    ocr = get_ocr()
    detector = get_detector()
    return {
        "ocr": {"available": ocr.available, "message": "支持扫描件识别" if ocr.available else "扫描件识别暂不可用，仍可审查可提取文本的文件"},
        "ner": {
            "available": detector.ner_available,
            "message": "支持姓名与地址识别" if detector.ner_available else "姓名与地址使用规则识别",
        },
        "regex": {"available": True, "message": "手机号、身份证、银行卡、邮箱识别已启用"},
        "fpe": {"available": True, "message": "支持保格式、可逆加密、国密级脱敏、不可逆摘要与字符遮盖"},
    }


@app.post("/api/v1/files")
async def upload_file(file: UploadFile = File(...)) -> dict:
    filename = Path(file.filename or "").name
    suffix = Path(filename).suffix.lower()
    if suffix not in ALLOWED_EXTENSIONS:
        raise HTTPException(415, "仅支持 DOCX、PDF、PNG、JPG/JPEG 文件")
    job_id, input_path = create_job(filename)
    size = 0
    try:
        with input_path.open("wb") as output:
            while chunk := await file.read(1024 * 1024):
                size += len(chunk)
                if size > MAX_FILE_SIZE:
                    raise HTTPException(413, f"文件不能超过 {MAX_FILE_SIZE // 1024 // 1024} MB")
                output.write(chunk)
        return process_file(input_path, filename)
    except HTTPException:
        shutil.rmtree(input_path.parent, ignore_errors=True)
        raise
    except Exception as exc:
        shutil.rmtree(input_path.parent, ignore_errors=True)
        raise HTTPException(422, f"文件处理失败：{exc}") from exc


@app.post("/api/v1/batches", status_code=202)
async def upload_batch(files: list[UploadFile] = File(...)) -> dict:
    if not 1 <= len(files) <= 20:
        raise HTTPException(422, "每批请选择 1 至 20 个文件")
    names = [Path(file.filename or "").name for file in files]
    if any(Path(name).suffix.lower() not in ALLOWED_EXTENSIONS for name in names):
        raise HTTPException(415, "仅支持 DOCX、PDF、PNG、JPG/JPEG 文件")

    saved: list[tuple[str, Path, str]] = []
    total_size = 0
    try:
        for file, name in zip(files, names):
            job_id, path = create_job(name)
            saved.append((name, path, job_id))
            size = 0
            with path.open("wb") as output:
                while chunk := await file.read(1024 * 1024):
                    size += len(chunk)
                    total_size += len(chunk)
                    if size > MAX_FILE_SIZE:
                        raise HTTPException(413, f"单个文件不能超过 {MAX_FILE_SIZE // 1024 // 1024} MB")
                    if total_size > 100 * 1024 * 1024:
                        raise HTTPException(413, "每批文件总量不能超过 100 MB")
                    output.write(chunk)
        return create_batch(saved)
    except Exception:
        for _, path, _ in saved:
            shutil.rmtree(path.parent, ignore_errors=True)
        raise


@app.post("/api/v1/structured/batches", status_code=202)
async def upload_structured_batch(
    files: list[UploadFile] = File(...), algorithms: list[str] = Form(...),
) -> dict:
    if not 1 <= len(files) <= 20 or len(algorithms) != len(files):
        raise HTTPException(422, "每批请选择 1 至 20 个文件，并为每份文件选择算法")
    names = [Path(file.filename or "").name for file in files]
    if any(Path(name).suffix.lower() not in STRUCTURED_EXTENSIONS for name in names):
        raise HTTPException(415, "仅支持 XLSX、CSV、TXT、JSON 文件")
    algorithms = [algorithm.lower() for algorithm in algorithms]
    if any(algorithm not in SUPPORTED_ALGORITHMS for algorithm in algorithms):
        raise HTTPException(422, "不支持的数据脱敏算法")

    saved: list[tuple[str, Path, str]] = []
    total_size = 0
    try:
        for file, name in zip(files, names):
            job_id, path = create_job(name)
            saved.append((name, path, job_id))
            size = 0
            limit = 20 * 1024 * 1024 if path.suffix == ".json" else 100 * 1024 * 1024
            with path.open("wb") as output:
                while chunk := await file.read(1024 * 1024):
                    size += len(chunk)
                    total_size += len(chunk)
                    if size > limit:
                        raise HTTPException(413, f"{path.suffix[1:].upper()} 文件不能超过 {limit // 1024 // 1024} MB")
                    if total_size > 100 * 1024 * 1024:
                        raise HTTPException(413, "每批文件总量不能超过 100 MB")
                    output.write(chunk)
        return create_batch(saved, mode="structured", algorithms=algorithms)
    except Exception:
        for _, path, _ in saved:
            shutil.rmtree(path.parent, ignore_errors=True)
        raise


@app.get("/api/v1/batches/{batch_id}")
def get_batch(batch_id: str) -> dict:
    _validate_job_id(batch_id)
    try:
        return public_batch(load_batch(batch_id))
    except FileNotFoundError as exc:
        raise HTTPException(404, "批量任务不存在") from exc


@app.get("/api/v1/batches/{batch_id}/download")
def download_batch(batch_id: str) -> FileResponse:
    batch = get_batch(batch_id)
    archive = BATCH_DIR / batch_id / "processed.zip"
    if batch["status"] not in {"completed", "partial"} or not archive.is_file():
        raise HTTPException(404, "批量导出文件尚未生成")
    return FileResponse(archive, filename="batch-processed.zip", media_type="application/zip")


@app.get("/api/v1/jobs/{job_id}")
def get_job(job_id: str) -> dict:
    _validate_job_id(job_id)
    try:
        return _public_result(load_job(job_id))
    except FileNotFoundError as exc:
        raise HTTPException(404, "任务不存在") from exc


@app.get("/api/v1/jobs/{job_id}/download")
def download(job_id: str, kind: str = "masked") -> FileResponse:
    _validate_job_id(job_id)
    if kind not in {"masked", "report"}:
        raise HTTPException(400, "kind 必须是 masked 或 report")
    try:
        result = load_job(job_id)
    except FileNotFoundError as exc:
        raise HTTPException(404, "任务不存在") from exc
    path = DATA_DIR / job_id / result["paths"][kind]
    if not path.exists():
        raise HTTPException(404, "结果文件不存在")
    media_type = "text/html" if kind == "report" else "application/octet-stream"
    return FileResponse(path, filename=path.name, media_type=media_type)


def _validate_job_id(job_id: str) -> None:
    if not re.fullmatch(r"[0-9a-f]{32}", job_id):
        raise HTTPException(404, "任务不存在")


@app.post("/api/v1/structured/files")
async def upload_structured_file(file: UploadFile = File(...)) -> dict:
    filename = Path(file.filename or "").name
    suffix = Path(filename).suffix.lower()
    if suffix not in STRUCTURED_EXTENSIONS:
        raise HTTPException(415, "仅支持 XLSX、CSV、TXT 和 JSON 文件")
    _, input_path = create_job(filename)
    size = 0
    try:
        with input_path.open("wb") as output:
            while chunk := await file.read(1024 * 1024):
                size += len(chunk)
                limit = 20 * 1024 * 1024 if suffix == ".json" else max(MAX_FILE_SIZE, 100 * 1024 * 1024)
                if size > limit:
                    raise HTTPException(413, f"{suffix[1:].upper()} 文件不能超过 {limit // 1024 // 1024} MB")
                output.write(chunk)
        return create_file_task(input_path, filename)
    except HTTPException:
        shutil.rmtree(input_path.parent, ignore_errors=True)
        raise
    except Exception as exc:
        shutil.rmtree(input_path.parent, ignore_errors=True)
        raise HTTPException(422, f"表格解析失败：{exc}") from exc


@app.post("/api/v1/structured/mysql")
def connect_mysql(request: MySQLRequest) -> dict:
    try:
        return create_mysql_task(request.model_dump())
    except Exception as exc:
        raise HTTPException(422, f"MySQL 连接或读取失败：{exc}") from exc


@app.get("/api/v1/structured/tasks/{task_id}")
def get_structured_task(task_id: str) -> dict:
    _validate_job_id(task_id)
    try:
        return public_task(load_structured_task(task_id))
    except FileNotFoundError as exc:
        raise HTTPException(404, "结构化任务不存在") from exc


@app.post("/api/v1/structured/tasks/{task_id}/execute")
def execute_structured_task(task_id: str, request: ExecuteRequest) -> dict:
    _validate_job_id(task_id)
    try:
        return start_task(task_id, [rule.model_dump() for rule in request.rules])
    except (StructuredTaskError, FPEError, TransformError, KeyStoreError, FileNotFoundError) as exc:
        raise HTTPException(422, str(exc)) from exc


@app.post("/api/v1/structured/tasks/{task_id}/ai-plan")
def plan_structured_task(task_id: str, request: AIPlanRequest) -> dict:
    _validate_job_id(task_id)
    try:
        task = load_structured_task(task_id)
        if task["status"] in {"queued", "running"}:
            raise StructuredTaskError("任务正在执行，请完成后再生成新方案")
        return build_ai_plan(task, request.prompt)
    except (AIPlanError, StructuredTaskError, FileNotFoundError) as exc:
        raise HTTPException(422, str(exc)) from exc


@app.post("/api/v1/structured/tasks/{task_id}/one-click")
def execute_structured_task_one_click(task_id: str, request: OneClickRequest | None = None) -> dict:
    _validate_job_id(task_id)
    try:
        return start_one_click_task(task_id, request.algorithm if request else "ff3-1")
    except (StructuredTaskError, FPEError, KeyStoreError, FileNotFoundError) as exc:
        raise HTTPException(422, str(exc)) from exc


@app.get("/api/v1/structured/tasks/{task_id}/download")
def download_structured_task(task_id: str) -> FileResponse:
    _validate_job_id(task_id)
    try:
        task = load_structured_task(task_id)
        path = output_path(task)
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    return FileResponse(path, filename=path.name, media_type="application/octet-stream")


@app.post("/api/v1/fpe/keys")
def generate_fpe_key(request: KeyRequest) -> dict:
    _validate_job_id(request.task_id)
    try:
        task = load_structured_task(request.task_id)
        if request.field not in task["fields"]:
            raise StructuredTaskError("字段不存在")
        key_id = get_keystore().generate(request.task_id, request.field)
        return {"key_id": key_id, "task_id": request.task_id, "field": request.field, "algorithm": "AES-128/FF3-1"}
    except (StructuredTaskError, FileNotFoundError) as exc:
        raise HTTPException(422, str(exc)) from exc


@app.post("/api/v1/fpe/keys/{key_id}/rotate")
def rotate_fpe_key(key_id: str) -> dict:
    try:
        store = get_keystore()
        task_id, field = store.binding(key_id)
        new_key_id = store.rotate(key_id)
        rebind_task_key(task_id, field, key_id, new_key_id)
        return {"key_id": new_key_id, "replaced_key_id": key_id, "old_key_status": "destroyed"}
    except KeyStoreError as exc:
        raise HTTPException(422, str(exc)) from exc


@app.post("/api/v1/fpe/decrypt")
def decrypt_fpe_value(request: DecryptRequest) -> dict:
    try:
        key = get_keystore().get(request.key_id, request.task_id, request.field)
        value = FF31FormatCipher().decrypt_authenticated(
            request.value,
            key,
            request.tweak,
            request.integrity_tag,
            request.radix,
            f"{request.task_id}:{request.field}",
        )
        return {"value": value}
    except (FPEError, KeyStoreError) as exc:
        # One generic response prevents callers from distinguishing key, tweak,
        # and authentication failures.
        raise HTTPException(422, "密钥、tweak 或完整性校验失败") from exc


@app.post("/api/v1/structured/decrypt")
def decrypt_structured_value(request: StructuredDecryptRequest) -> dict:
    _validate_job_id(request.task_id)
    try:
        if request.algorithm not in ENCRYPTION_ALGORITHMS:
            raise TransformError("此算法不支持解密")
        key = get_keystore().get(request.key_id, request.task_id, request.field)
        value = decrypt_authenticated(request.value, key, request.algorithm, f"{request.task_id}:{request.field}")
        return {"value": value}
    except (TransformError, KeyStoreError) as exc:
        raise HTTPException(422, "密钥、字段绑定或密文校验失败") from exc


app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")
