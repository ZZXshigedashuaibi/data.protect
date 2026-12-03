from __future__ import annotations

import json
import threading
import time
import uuid
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

from .config import DATA_DIR
from .lexicon import LexiconPolicy, load_lexicon
from .service import load_job, process_file
from .structured import create_file_task, load_structured_task, start_one_click_task


BATCH_DIR = DATA_DIR / "batches"
_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="document-batch")
_lock = threading.RLock()


def create_batch(files: list[tuple[str, Path, str]], mode: str = "document", algorithms: list[str] | None = None) -> dict:
    # A batch uses one lexicon snapshot, including files waiting in the queue.
    policy = LexiconPolicy(load_lexicon())
    batch_id = uuid.uuid4().hex
    batch_dir = BATCH_DIR / batch_id
    batch_dir.mkdir(parents=True, exist_ok=False)
    batch = {
        "batch_id": batch_id,
        "mode": mode,
        "status": "queued",
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "items": [
            {"name": name, "job_id": job_id, "status": "queued", "error": None,
             "risk": None, "entity_count": None, "downloads": None, "progress": 0,
             "algorithm": algorithms[index] if algorithms else None, "stage": "等待处理"}
            for index, (name, _, job_id) in enumerate(files)
        ],
    }
    _save(batch)
    _executor.submit(_run_batch, batch_id, files, policy)
    return public_batch(batch)


def _save(batch: dict) -> None:
    path = BATCH_DIR / batch["batch_id"] / "batch.json"
    with _lock:
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(batch, ensure_ascii=False, indent=2), encoding="utf-8")
        temporary.replace(path)


def load_batch(batch_id: str) -> dict:
    path = BATCH_DIR / batch_id / "batch.json"
    with _lock:
        if not path.is_file():
            raise FileNotFoundError(batch_id)
        return json.loads(path.read_text(encoding="utf-8"))


def public_batch(batch: dict) -> dict:
    items = batch["items"]
    completed = sum(item["status"] == "completed" for item in items)
    failed = sum(item["status"] == "failed" for item in items)
    return {
        **batch,
        "total": len(items),
        "completed_count": completed,
        "failed_count": failed,
        "progress": round(sum(item.get("progress", 100 if item["status"] in {"completed", "failed"} else 0) for item in items) / len(items)) if items else 0,
        "download": f"/api/v1/batches/{batch['batch_id']}/download"
        if batch["status"] in {"completed", "partial"} and (BATCH_DIR / batch["batch_id"] / "processed.zip").is_file() else None,
    }


def _run_batch(batch_id: str, files: list[tuple[str, Path, str]], policy: LexiconPolicy) -> None:
    batch = load_batch(batch_id)
    batch["status"] = "running"
    _save(batch)
    for index, (name, path, _) in enumerate(files):
        item = batch["items"][index]
        item["status"] = "running"
        _save(batch)
        try:
            if batch["mode"] == "structured":
                create_file_task(path, name)
                start_one_click_task(item["job_id"], item["algorithm"], policy)
                while True:
                    task = load_structured_task(item["job_id"])
                    if task["status"] in {"completed", "failed"}:
                        break
                    progress = int(task.get("progress", 0))
                    stage = task.get("stage", "处理中")
                    if progress != item["progress"] or stage != item["stage"]:
                        item.update(progress=progress, stage=stage)
                        _save(batch)
                    time.sleep(0.2)
                if task["status"] == "failed":
                    raise RuntimeError(task.get("error") or "数据脱敏失败")
                item.update(status="completed", progress=100, stage="完成",
                            rows_processed=task.get("rows_processed", 0), field_count=len(task["rules"]),
                            downloads={"masked": f"/api/v1/structured/tasks/{item['job_id']}/download"})
            else:
                result = process_file(path, name, policy)
                item.update(status="completed", progress=100, stage="完成", risk=result["risk"]["level"],
                            entity_count=len(result["entities"]), downloads=result["downloads"])
        except Exception as exc:
            item.update(status="failed", progress=100, stage="失败", error=str(exc)[:300])
        _save(batch)

    successes = [item for item in batch["items"] if item["status"] == "completed"]
    if successes:
        archive = BATCH_DIR / batch_id / "processed.zip"
        try:
            with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as output:
                for index, item in enumerate(batch["items"], 1):
                    if item["status"] != "completed":
                        continue
                    if batch["mode"] == "structured":
                        task = load_structured_task(item["job_id"])
                        filename = task["paths"]["output"]
                        output.write(DATA_DIR / item["job_id"] / filename, f"{index:03d}_{filename}")
                    else:
                        result = load_job(item["job_id"])
                        for kind in ("masked", "report"):
                            filename = result["paths"][kind]
                            source = DATA_DIR / item["job_id"] / filename
                            output.write(source, f"{index:03d}_{filename}")
        except Exception as exc:
            archive.unlink(missing_ok=True)
            batch["archive_error"] = str(exc)[:300]

    batch["status"] = "completed" if len(successes) == len(files) else "partial" if successes else "failed"
    batch["finished_at"] = datetime.now().isoformat(timespec="seconds")
    _save(batch)
