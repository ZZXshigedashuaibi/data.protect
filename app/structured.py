from __future__ import annotations

import csv
import json
import os
import re
import secrets
import shutil
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

from .algorithms import ENCRYPTION_ALGORITHMS, SUPPORTED_ALGORITHMS, TransformError, encrypt_authenticated, mask_value, salted_sha256
from .config import DATA_DIR
from .fpe import FF31FormatCipher, FPEError, validate_tweak
from .keystore import KeyStoreError, get_keystore
from .lexicon import LexiconPolicy, load_lexicon


class StructuredTaskError(ValueError):
    pass


_executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="fpe-task")
_write_lock = threading.Lock()


def _task_path(task_id: str) -> Path:
    return DATA_DIR / task_id / "structured.json"


def _write_task(task: dict[str, Any]) -> None:
    path = _task_path(task["task_id"])
    temp = path.with_suffix(".tmp")
    with _write_lock:
        temp.write_text(json.dumps(task, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(temp, path)


def load_structured_task(task_id: str) -> dict[str, Any]:
    path = _task_path(task_id)
    with _write_lock:
        if not path.exists():
            raise FileNotFoundError(task_id)
        return json.loads(path.read_text(encoding="utf-8"))


def public_task(task: dict[str, Any]) -> dict[str, Any]:
    result = deepcopy(task)
    result.pop("paths", None)
    if "mysql" in result.get("source", {}):
        result["source"]["mysql"].pop("password", None)
    return result


def _read_csv_sample(path: Path, limit: int = 8) -> tuple[list[str], list[dict[str, str]], str]:
    with path.open("r", encoding="utf-8-sig", newline="") as source:
        sample = source.read(8192)
        source.seek(0)
        try:
            dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
        except csv.Error:
            dialect = csv.excel
        reader = csv.DictReader(source, dialect=dialect)
        fields = [str(item) for item in (reader.fieldnames or [])]
        rows = [{key: value or "" for key, value in row.items() if key is not None} for row in _take(reader, limit)]
        return fields, rows, dialect.delimiter


def _read_xlsx_sample(path: Path, limit: int = 8) -> tuple[list[str], list[dict[str, str]], str]:
    from openpyxl import load_workbook

    workbook = load_workbook(path, read_only=True, data_only=False)
    sheet = workbook[workbook.sheetnames[0]]
    iterator = sheet.iter_rows(values_only=True)
    header_values = next(iterator, ())
    fields = [str(value).strip() if value is not None else "" for value in header_values]
    rows = []
    for values in _take(iterator, limit):
        rows.append({field: "" if value is None else str(value) for field, value in zip(fields, values) if field})
    title = sheet.title
    workbook.close()
    return fields, rows, title


_TXT_FIELD = re.compile(r"^([ \t]*[^=:\uff1a\r\n]{1,80}?)([=:\uff1a])([ \t]*)(.*)$")


def _txt_record(line: str) -> tuple[str, str, str, str]:
    body = line.rstrip("\r\n")
    newline = line[len(body):]
    match = _TXT_FIELD.match(body)
    if match and match.group(1).strip():
        return match.group(1).strip(), match.group(1) + match.group(2) + match.group(3), match.group(4), newline
    return "内容", "", body, newline


def _read_txt_sample(path: Path, limit: int = 8) -> tuple[list[str], list[dict[str, str]], str]:
    fields: list[str] = []
    rows: list[dict[str, str]] = []
    with path.open("r", encoding="utf-8-sig", newline="") as source:
        for line_index, line in enumerate(source):
            if line_index >= 256:
                break
            field, _, value, _ = _txt_record(line)
            if not value.strip():
                continue
            if field not in fields and len(fields) < 64:
                fields.append(field)
            if field in fields and (len(rows) < limit or not any(field in row for row in rows)) and len(rows) < 64:
                rows.append({field: value})
    return fields, rows, "逐行文本"


def _json_records(data: Any) -> list[dict[str, Any]]:
    if isinstance(data, dict):
        return [data]
    if isinstance(data, list) and data and all(isinstance(item, dict) for item in data):
        return data
    raise StructuredTaskError("JSON 顶层必须是对象或非空的对象数组")


def _flatten_json(record: dict[str, Any], prefix: str = "") -> dict[str, Any]:
    fields: dict[str, Any] = {}
    for key, value in record.items():
        if "." in key:
            raise StructuredTaskError("JSON 键名不能包含点号（字段路径分隔符）")
        path = f"{prefix}.{key}" if prefix else key
        if isinstance(value, dict):
            fields.update(_flatten_json(value, path))
        elif not isinstance(value, list):
            fields[path] = value
    return fields


def _read_json_sample(path: Path, limit: int = 8) -> tuple[list[str], list[dict[str, Any]], str]:
    with path.open("r", encoding="utf-8-sig") as source:
        records = _json_records(json.load(source))
    rows = [_flatten_json(record) for record in records[:limit]]
    fields = list(dict.fromkeys(key for row in rows for key, value in row.items() if isinstance(value, str)))
    return fields, rows, "对象数组" if isinstance(records, list) and len(records) > 1 else "对象"


def _take(items: Iterable[Any], limit: int) -> list[Any]:
    result = []
    for item in items:
        if len(result) >= limit:
            break
        result.append(item)
    return result


def create_file_task(input_path: Path, original_name: str) -> dict[str, Any]:
    suffix = input_path.suffix.lower()
    if suffix == ".csv":
        fields, sample, detail = _read_csv_sample(input_path)
    elif suffix == ".xlsx":
        fields, sample, detail = _read_xlsx_sample(input_path)
    elif suffix == ".txt":
        fields, sample, detail = _read_txt_sample(input_path)
    elif suffix == ".json":
        fields, sample, detail = _read_json_sample(input_path)
    else:
        raise StructuredTaskError("仅支持 XLSX、CSV、TXT 和 JSON 文件")
    fields = [field for field in fields if field]
    if not fields:
        raise StructuredTaskError("未识别到可处理的文本字段")
    task = {
        "task_id": input_path.parent.name,
        "status": "draft",
        "progress": 0,
        "stage": "字段配置",
        "source": {"type": "file", "name": original_name, "format": suffix[1:], "detail": detail},
        "fields": fields,
        "sample": sample,
        "preview": [],
        "rules": [],
        "warnings": [],
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "paths": {"source": input_path.name},
    }
    _write_task(task)
    return public_task(task)


def _mysql_connect(config: dict[str, Any], streaming: bool = False):
    import pymysql

    cursor = pymysql.cursors.SSCursor if streaming else pymysql.cursors.Cursor
    return pymysql.connect(
        host=config["host"],
        port=int(config.get("port", 3306)),
        user=config["user"],
        password=config["password"],
        database=config["database"],
        charset="utf8mb4",
        connect_timeout=8,
        read_timeout=120,
        cursorclass=cursor,
    )


def _identifier(value: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9_$\u4e00-\u9fff]+", value):
        raise StructuredTaskError("MySQL 表名包含不允许的字符")
    return f"`{value.replace('`', '``')}`"


def create_mysql_task(config: dict[str, Any]) -> dict[str, Any]:
    plain_config = dict(config)
    table = _identifier(str(plain_config["table"]))
    connection = _mysql_connect(plain_config)
    try:
        with connection.cursor() as cursor:
            cursor.execute(f"SELECT * FROM {table} LIMIT 8")
            fields = [item[0] for item in cursor.description or []]
            sample = [dict(zip(fields, ("" if value is None else str(value) for value in row))) for row in cursor.fetchall()]
    finally:
        connection.close()
    task_id = uuid.uuid4().hex
    job_dir = DATA_DIR / task_id
    job_dir.mkdir(parents=True, exist_ok=False)
    stored_config = dict(plain_config)
    stored_config["password"] = get_keystore().protect(str(plain_config["password"]))
    task = {
        "task_id": task_id,
        "status": "draft",
        "progress": 0,
        "stage": "字段配置",
        "source": {
            "type": "mysql",
            "name": f"{plain_config['database']}.{plain_config['table']}",
            "format": "mysql",
            "mysql": stored_config,
        },
        "fields": fields,
        "sample": sample,
        "preview": [],
        "rules": [],
        "warnings": [],
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "paths": {},
    }
    _write_task(task)
    return public_task(task)


def _prepare_rules(task: dict[str, Any], rules: list[dict[str, Any]], policy: LexiconPolicy) -> tuple[list[dict[str, Any]], dict[str, bytes]]:
    if not rules and not policy.blacklist:
        raise StructuredTaskError("至少需要为一个字段配置脱敏规则")
    known = set(task["fields"])
    prepared: list[dict[str, Any]] = []
    keys: dict[str, bytes] = {}
    store = get_keystore()
    seen: set[str] = set()
    for raw in rules:
        field = str(raw.get("field", ""))
        if field not in known:
            raise StructuredTaskError(f"字段不存在：{field}")
        if field in seen:
            raise StructuredTaskError(f"字段重复配置：{field}")
        seen.add(field)
        algorithm = str(raw.get("algorithm", "ff3-1")).lower()
        if algorithm not in SUPPORTED_ALGORITHMS:
            raise StructuredTaskError(f"不支持的脱敏算法：{algorithm}")
        rule: dict[str, Any] = {"field": field, "algorithm": algorithm}
        if algorithm == "ff3-1":
            rule["tweak"] = validate_tweak(str(raw.get("tweak", "")))
            rule["radix"] = str(raw.get("radix", "auto")).lower()
            if rule["radix"] not in {"auto", "10", "26"}:
                raise StructuredTaskError("Radix 仅支持 auto、10 或 26")
        elif algorithm == "mask":
            try:
                rule["keep_start"] = int(raw.get("keep_start", 0))
                rule["keep_end"] = int(raw.get("keep_end", 0))
            except (TypeError, ValueError) as exc:
                raise StructuredTaskError("Mask 首尾保留字符数必须是整数") from exc
            rule["mask_char"] = str(raw.get("mask_char", "*"))
            mask_value("sample", rule["keep_start"], rule["keep_end"], rule["mask_char"])
        if algorithm in {"ff3-1", *ENCRYPTION_ALGORITHMS}:
            reversible = bool(raw.get("reversible", True))
            key_id = raw.get("key_id")
            if reversible:
                if key_id:
                    key = store.get(str(key_id), task["task_id"], field)
                else:
                    key_id = store.generate(task["task_id"], field)
                    key = store.get(key_id, task["task_id"], field)
            else:
                key_id = None
                key = secrets.token_bytes(16)
            rule.update({"reversible": reversible, "key_id": key_id})
            keys[field] = key
        else:
            if raw.get("key_id"):
                raise StructuredTaskError(f"{algorithm} 不使用密钥")
            rule.update({"reversible": False, "key_id": None})
        prepared.append(rule)
    return prepared, keys


def suggest_rules(task: dict[str, Any], algorithm: str = "ff3-1", policy: LexiconPolicy | None = None) -> list[dict[str, Any]]:
    """Build one-click rules for populated fields, probing FF3-1 safety when selected."""
    if algorithm not in SUPPORTED_ALGORITHMS:
        raise StructuredTaskError(f"不支持的一键脱敏算法：{algorithm}")
    cipher = FF31FormatCipher() if algorithm == "ff3-1" else None
    probe_key = bytes(16)
    rules: list[dict[str, Any]] = []
    for field in task.get("fields", []):
        values = [
            str(row[field]) for row in task.get("sample", [])
            if row.get(field) not in {None, ""}
            and not (task["source"]["format"] == "xlsx" and str(row[field]).startswith("="))
        ]
        if not values:
            continue
        if algorithm != "ff3-1":
            rule: dict[str, Any] = {"field": field, "algorithm": algorithm}
            if algorithm in ENCRYPTION_ALGORITHMS:
                rule["reversible"] = True
            elif algorithm == "mask":
                rule.update({"keep_start": 3, "keep_end": 4, "mask_char": "*"})
            rules.append(rule)
            continue
        if all(value.isdigit() or (len(value) == 18 and value[:-1].isdigit() and value[-1] in "Xx") for value in values):
            radix = "10"
        elif all(re.fullmatch(r"[A-Za-z]+", value) for value in values):
            radix = "26"
        else:
            radix = "auto"
        tweak = secrets.token_hex(7).upper()
        try:
            for value in values:
                cipher.encrypt(value, probe_key, tweak, radix)
        except FPEError:
            continue
        rules.append(
            {"field": field, "algorithm": "ff3-1", "radix": radix, "tweak": tweak, "reversible": True, "key_id": None}
        )
    if not rules and not (policy.blacklist if policy is not None else load_lexicon()["blacklist"]):
        message = "样例中没有满足 FF3-1 安全域要求的字段" if algorithm == "ff3-1" else "样例中没有非空可处理字段"
        raise StructuredTaskError(f"{message}，请改用手动配置")
    return rules


def start_one_click_task(task_id: str, algorithm: str = "ff3-1", policy: LexiconPolicy | None = None) -> dict[str, Any]:
    task = load_structured_task(task_id)
    return start_task(task_id, suggest_rules(task, algorithm, policy), policy)


def start_task(task_id: str, rules: list[dict[str, Any]], policy: LexiconPolicy | None = None) -> dict[str, Any]:
    task = load_structured_task(task_id)
    if task["status"] not in {"draft", "failed", "completed"}:
        raise StructuredTaskError("任务正在执行")
    policy = policy if policy is not None else LexiconPolicy(load_lexicon())
    prepared, keys = _prepare_rules(task, rules, policy)
    task.update({"status": "queued", "progress": 1, "stage": "等待执行", "rules": prepared,
                 "blacklist_hits": 0, "lexicon_overrides": 0, "error": None})
    _write_task(task)
    _executor.submit(_run_task, task_id, keys, policy)
    return public_task(task)


def _update(task: dict[str, Any], progress: int, stage: str) -> None:
    task["progress"] = max(task.get("progress", 0), min(progress, 99))
    task["stage"] = stage
    _write_task(task)


def _run_task(task_id: str, keys: dict[str, bytes], policy: LexiconPolicy) -> None:
    task = load_structured_task(task_id)
    task.update({"status": "running", "progress": 3, "stage": "读取数据"})
    _write_task(task)
    try:
        if task["source"]["type"] == "file":
            suffix = Path(task["paths"]["source"]).suffix.lower()
            if suffix == ".csv":
                _process_csv(task, keys, policy)
            elif suffix == ".xlsx":
                _process_xlsx(task, keys, policy)
            elif suffix == ".txt":
                _process_txt(task, keys, policy)
            elif suffix == ".json":
                _process_json(task, keys, policy)
            else:
                raise StructuredTaskError("不支持的文件格式")
        else:
            _process_mysql(task, keys, policy)
        task["status"] = "completed"
        task["progress"] = 100
        task["stage"] = "完成"
        task["completed_at"] = datetime.now().isoformat(timespec="seconds")
        _write_task(task)
    except Exception as exc:
        task = load_structured_task(task_id)
        task.update({"status": "failed", "stage": "执行失败", "error": str(exc)})
        _write_task(task)
    finally:
        keys.clear()


def _transform_row(
    task: dict[str, Any], row: dict[str, Any], keys: dict[str, bytes], preview: list[dict[str, Any]],
    cipher: FF31FormatCipher, policy: LexiconPolicy
) -> dict[str, Any]:
    result = dict(row)
    preview_before: dict[str, str] = {}
    preview_after: dict[str, str] = {}
    preview_tags: dict[str, str] = {}
    rules = {rule["field"]: rule for rule in task["rules"]}
    fields = row.keys() if policy.blacklist else rules.keys()
    for field in fields:
        rule = rules.get(field)
        raw = row.get(field)
        if raw is None or raw == "" or (
            task["source"]["format"] == "xlsx" and isinstance(raw, str) and raw.startswith("=")
        ):
            continue
        if rule is None and not isinstance(raw, str):
            continue
        value = str(raw)
        whites = policy.white_spans(value)
        blacks = policy.black_spans(value, whites)
        if not rule and not blacks:
            continue
        task["blacklist_hits"] += len(blacks)
        binding = f"{task['task_id']}:{field}"
        if rule and not whites:
            algorithm = rule["algorithm"]
            if algorithm == "ff3-1":
                try:
                    envelope = cipher.encrypt_authenticated(value, keys[field], rule["tweak"], rule["radix"], binding)
                    result[field] = envelope.value
                    if blacks:
                        task["lexicon_overrides"] += 1
                        chars = list(result[field])
                        for start, end in blacks:
                            chars[start:end] = "*" * (end - start)
                        result[field] = "".join(chars)
                    else:
                        preview_tags[field] = envelope.integrity_tag
                except FPEError:
                    if not blacks:
                        raise
                    task["lexicon_overrides"] += 1
                    result[field] = policy.force_mask(value, whites)
            elif algorithm in ENCRYPTION_ALGORITHMS:
                result[field] = encrypt_authenticated(value, keys[field], algorithm, binding)
            elif algorithm == "sha-256":
                result[field] = salted_sha256(value)
            elif algorithm == "mask":
                masked = mask_value(value, rule["keep_start"], rule["keep_end"], rule["mask_char"])
                chars = list(masked)
                for start, end in blacks:
                    chars[start:end] = "*" * (end - start)
                result[field] = "".join(chars)
        elif rule and whites:
            task["lexicon_overrides"] += 1
            result[field] = policy.mask_except_white(value, whites)
        elif blacks:
            result[field] = policy.force_mask(value, whites)
        if result[field] != raw:
            preview_before[field] = value
            preview_after[field] = str(result[field])
    if preview_before and len(preview) < 20:
        preview.append({"before": preview_before, "after": preview_after, "integrity_tags": preview_tags})
    return result


def _output_name(task: dict[str, Any], extension: str) -> str:
    suffix = "FPE" if task["rules"] and all(rule["algorithm"] == "ff3-1" for rule in task["rules"]) else "脱敏"
    stem = Path(task["source"]["name"]).stem if task["source"]["type"] == "file" else task["source"]["name"].replace(".", "_")
    return f"{stem}_{suffix}.{extension}"


def _process_csv(task: dict[str, Any], keys: dict[str, bytes], policy: LexiconPolicy) -> None:
    source = DATA_DIR / task["task_id"] / task["paths"]["source"]
    output_name = _output_name(task, "csv")
    output = source.parent / output_name
    preview: list[dict[str, Any]] = []
    cipher = FF31FormatCipher()
    delimiter = task["source"].get("detail", ",")
    with source.open("r", encoding="utf-8-sig", newline="") as input_file, output.open(
        "w", encoding="utf-8-sig", newline=""
    ) as output_file:
        reader = csv.DictReader(input_file, delimiter=delimiter)
        writer = csv.DictWriter(output_file, fieldnames=reader.fieldnames, delimiter=delimiter)
        writer.writeheader()
        for index, row in enumerate(reader, start=1):
            writer.writerow(_transform_row(task, row, keys, preview, cipher, policy))
            if index % 1000 == 0:
                _update(task, min(90, 5 + index // 1000), f"已处理 {index:,} 行")
    task["preview"] = preview
    task["paths"]["output"] = output_name
    task["rows_processed"] = index if "index" in locals() else 0
    _update(task, 96, "生成导出文件")


def _process_txt(task: dict[str, Any], keys: dict[str, bytes], policy: LexiconPolicy) -> None:
    source = DATA_DIR / task["task_id"] / task["paths"]["source"]
    output_name = _output_name(task, "txt")
    output = source.parent / output_name
    preview: list[dict[str, Any]] = []
    cipher = FF31FormatCipher()
    with source.open("rb") as binary_source:
        has_bom = binary_source.read(3) == b"\xef\xbb\xbf"
    with source.open("r", encoding="utf-8-sig", newline="") as input_file, output.open(
        "w", encoding="utf-8-sig" if has_bom else "utf-8", newline=""
    ) as output_file:
        count = 0
        for line in input_file:
            field, prefix, value, newline = _txt_record(line)
            transformed = _transform_row(task, {field: value}, keys, preview, cipher, policy) if value else {field: value}
            output_file.write(prefix + transformed[field] + newline)
            count += 1
            if count % 1000 == 0:
                _update(task, min(90, 5 + count // 1000), f"已处理 {count:,} 行")
    task["preview"] = preview
    task["paths"]["output"] = output_name
    task["rows_processed"] = count
    _update(task, 96, "生成 TXT 导出")


def _process_json(task: dict[str, Any], keys: dict[str, bytes], policy: LexiconPolicy) -> None:
    source = DATA_DIR / task["task_id"] / task["paths"]["source"]
    output_name = _output_name(task, "json")
    output = source.parent / output_name
    with source.open("r", encoding="utf-8-sig") as input_file:
        data = json.load(input_file)
    records = _json_records(data)
    preview: list[dict[str, Any]] = []
    cipher = FF31FormatCipher()
    selected = {rule["field"] for rule in task["rules"]}
    for index, record in enumerate(records, start=1):
        flat = _flatten_json(record)
        for field in selected & flat.keys():
            if flat[field] is not None and not isinstance(flat[field], str):
                raise StructuredTaskError(f"JSON 字段 {field} 含非字符串值，无法保持原有数据类型")
        transformed = _transform_row(task, flat, keys, preview, cipher, policy)
        for field in flat.keys():
            if transformed[field] != flat[field]:
                target = record
                parts = field.split(".")
                for part in parts[:-1]:
                    target = target[part]
                target[parts[-1]] = transformed[field]
        if index % 500 == 0:
            _update(task, min(90, 5 + int(index / len(records) * 85)), f"已处理 {index:,}/{len(records):,} 条")
    _update(task, 93, "生成 JSON 导出")
    with output.open("w", encoding="utf-8") as output_file:
        json.dump(data, output_file, ensure_ascii=False, indent=2)
        output_file.write("\n")
    task["preview"] = preview
    task["paths"]["output"] = output_name
    task["rows_processed"] = len(records)
    _update(task, 98, "校验导出文件")


def _process_xlsx(task: dict[str, Any], keys: dict[str, bytes], policy: LexiconPolicy) -> None:
    from openpyxl import load_workbook

    source = DATA_DIR / task["task_id"] / task["paths"]["source"]
    output_name = _output_name(task, "xlsx")
    output = source.parent / output_name
    shutil.copy2(source, output)
    workbook = load_workbook(output, data_only=False)
    total_rows = max(1, sum(max(0, sheet.max_row - 1) for sheet in workbook.worksheets))
    processed = 0
    preview: list[dict[str, Any]] = []
    cipher = FF31FormatCipher()
    for sheet in workbook.worksheets:
        headers = {str(cell.value).strip(): cell.column for cell in sheet[1] if cell.value is not None}
        active_rules = [rule for rule in task["rules"] if rule["field"] in headers]
        for row_index in range(2, sheet.max_row + 1):
            fields = headers if policy.blacklist else {rule["field"]: headers[rule["field"]] for rule in active_rules}
            source_row = {field: sheet.cell(row_index, column).value for field, column in fields.items()}
            transformed = _transform_row(task, source_row, keys, preview, cipher, policy)
            for field in fields:
                if field in transformed and transformed[field] != source_row[field]:
                    sheet.cell(row_index, headers[field]).value = transformed[field]
            processed += 1
            if processed % 500 == 0:
                _update(task, min(90, 5 + int(processed / total_rows * 85)), f"已处理 {processed:,}/{total_rows:,} 行")
    _update(task, 93, "保存工作簿结构")
    workbook.save(output)
    workbook.close()
    task["preview"] = preview
    task["paths"]["output"] = output_name
    task["rows_processed"] = processed
    _update(task, 98, "校验导出文件")


def _process_mysql(task: dict[str, Any], keys: dict[str, bytes], policy: LexiconPolicy) -> None:
    config = dict(task["source"]["mysql"])
    config["password"] = get_keystore().reveal(config["password"])
    table = _identifier(str(config["table"]))
    output_name = _output_name(task, "csv")
    output = DATA_DIR / task["task_id"] / output_name
    preview: list[dict[str, Any]] = []
    cipher = FF31FormatCipher()
    connection = _mysql_connect(config, streaming=True)
    try:
        with connection.cursor() as cursor, output.open("w", encoding="utf-8-sig", newline="") as stream:
            cursor.execute(f"SELECT * FROM {table}")
            fields = [item[0] for item in cursor.description or []]
            writer = csv.DictWriter(stream, fieldnames=fields)
            writer.writeheader()
            for index, values in enumerate(cursor, start=1):
                row = dict(zip(fields, values))
                writer.writerow(_transform_row(task, row, keys, preview, cipher, policy))
                if index % 1000 == 0:
                    _update(task, min(90, 5 + index // 1000), f"已流式处理 {index:,} 行")
    finally:
        connection.close()
        config["password"] = ""
    task["preview"] = preview
    task["paths"]["output"] = output_name
    task["rows_processed"] = index if "index" in locals() else 0
    _update(task, 98, "生成 CSV 导出")


def output_path(task: dict[str, Any]) -> Path:
    name = task.get("paths", {}).get("output")
    if not name:
        raise FileNotFoundError("任务尚未生成导出文件")
    return DATA_DIR / task["task_id"] / name


def rebind_task_key(task_id: str, field: str, old_key_id: str, new_key_id: str) -> None:
    task = load_structured_task(task_id)
    changed = False
    for rule in task.get("rules", []):
        if rule.get("field") == field and rule.get("key_id") == old_key_id:
            rule["key_id"] = new_key_id
            changed = True
    if changed:
        _write_task(task)
