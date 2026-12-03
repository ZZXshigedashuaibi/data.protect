from __future__ import annotations

import shutil
import time
import tracemalloc

from app.service import create_job
from app.structured import create_file_task, load_structured_task, start_task


def main(rows: int = 100_000) -> None:
    _, source = create_job("benchmark.csv")
    try:
        with source.open("w", encoding="utf-8", newline="") as stream:
            stream.write("phone,email\n")
            for index in range(rows):
                stream.write(f"138{index % 100_000_000:08d},user{index:06d}@example.com\n")
        task = create_file_task(source, "benchmark.csv")
        tracemalloc.start()
        started = time.perf_counter()
        start_task(
            task["task_id"],
            [
                {"field": "phone", "radix": "10", "tweak": "CBD09280979564", "reversible": False},
                {"field": "email", "radix": "auto", "tweak": "00112233445566", "reversible": False},
            ],
        )
        while True:
            current = load_structured_task(task["task_id"])
            if current["status"] in {"completed", "failed"}:
                break
            time.sleep(0.05)
        elapsed = time.perf_counter() - started
        _, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        if current["status"] != "completed" or current.get("rows_processed") != rows:
            raise RuntimeError(current.get("error") or "benchmark did not process all rows")
        print(f"rows={rows} elapsed={elapsed:.2f}s peak_python_memory={peak / 1024 / 1024:.1f}MiB")
    finally:
        shutil.rmtree(source.parent, ignore_errors=True)


if __name__ == "__main__":
    main()
