"""Windows desktop entry point; keep heavyweight AI imports in the child runtime."""
from __future__ import annotations

import argparse
import ctypes
import hashlib
import html
import io
import json
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
import threading
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from zipfile import ZipFile

VERSION = "1.0.0"
TITLE = "数匿云"
ROOT = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent
RESOURCES = Path(getattr(sys, "_MEIPASS", ROOT))


class DesktopInstance:
    """One window per user profile protects keys and avoids duplicate AI runtimes."""

    def __init__(self, home: Path):
        self.handle = None
        if os.name == "nt":
            from ctypes import wintypes
            self.kernel = ctypes.WinDLL("kernel32", use_last_error=True)
            self.kernel.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
            self.kernel.CreateMutexW.restype = wintypes.HANDLE
            self.kernel.CloseHandle.argtypes = [wintypes.HANDLE]
            key = hashlib.sha256(str(home.resolve()).casefold().encode("utf-8")).hexdigest()[:24]
            self.handle = self.kernel.CreateMutexW(None, False, "Local\\ShuNiYun-" + key)
            if not self.handle:
                raise ctypes.WinError(ctypes.get_last_error())
            if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
                self.close()
                raise RuntimeError("数匿云已在运行，请切换到已打开的窗口。")

    def close(self):
        if self.handle:
            self.kernel.CloseHandle(self.handle)
            self.handle = None


def user_home(override: Path | None = None) -> Path:
    if override:
        return override.resolve()
    return Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local"))) / "ShuNiYun"


def setup_logging(home: Path) -> None:
    logs = home / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(logs / "desktop.log", maxBytes=2_000_000, backupCount=3, encoding="utf-8")
    logging.basicConfig(level=logging.INFO, handlers=[handler], format="%(asctime)s %(levelname)s %(message)s")
    # --windowed executables have no console; third-party libraries expect streams.
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(logs / "window.log", "a", encoding="utf-8")


class Backend:
    def __init__(self, home: Path, root: Path = ROOT):
        self.home, self.root = home, root
        self.process: subprocess.Popen | None = None
        self.url: str | None = None
        self.token = secrets.token_urlsafe(32)
        self.cancelled = threading.Event()
        self._lock = threading.RLock()
        self._temp = None
        self._log = None

    def start(self, timeout: float = 180) -> str:
        with self._lock:
            if self.cancelled.is_set():
                raise RuntimeError("启动已取消")
            run = self.home / "run"
            run.mkdir(parents=True, exist_ok=True)
            self._temp = tempfile.TemporaryDirectory(prefix="session-", dir=run)
            state = Path(self._temp.name) / "ready.json"
            bundled = self.root / "runtime" / "python.exe"
            backend_root = self.root / "backend" if bundled.exists() else self.root
            interpreter = bundled if bundled.exists() else Path(sys.executable)
            script = backend_root / "desktop_backend.py"
            if not script.exists() or (getattr(sys, "frozen", False) and not bundled.exists()):
                raise RuntimeError("应用文件不完整，请重新解压整个桌面版文件夹。")
            model_dir = backend_root / "data" / "models"
            env = os.environ.copy()
            for name in ("PYTHONHOME", "PYTHONPATH"):
                env.pop(name, None)
            env.update({"SHUNIYUN_HOME": str(self.home / "data"),
                        "SHUNIYUN_MODEL_DIR": str(model_dir),
                        "SHUNIYUN_DESKTOP_TOKEN": self.token,
                        "PADDLE_OCR_BASE_DIR": str(model_dir / "paddleocr"),
                        "HF_HOME": str(model_dir / "huggingface"),
                        "TORCH_HOME": str(model_dir / "torch"),
                        "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1",
                        "HF_HUB_DISABLE_TELEMETRY": "1", "DO_NOT_TRACK": "1",
                        "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1",
                        "PYTHONDONTWRITEBYTECODE": "1"})
            logs = self.home / "logs"
            logs.mkdir(parents=True, exist_ok=True)
            # Bound the startup log between launches without deleting current-session logs.
            log_path = logs / "backend.log"
            if log_path.exists() and log_path.stat().st_size > 5_000_000:
                log_path.replace(logs / "backend.previous.log")
            self._log = log_path.open("ab")
            self.process = subprocess.Popen(
                [str(interpreter), "-B", str(script), "--state", str(state), "--parent-pid", str(os.getpid())],
                cwd=backend_root, env=env, stdin=subprocess.DEVNULL, stdout=self._log, stderr=self._log,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline and not self.cancelled.wait(0.1):
            if self.process.poll() is not None:
                raise RuntimeError(f"本地处理服务启动失败（{self.process.returncode}），请查看运行日志。")
            if state.exists():
                self.url = json.loads(state.read_text(encoding="utf-8"))["url"]
                self.request("/api/v1/capabilities")
                return self.url
        raise RuntimeError("启动已取消" if self.cancelled.is_set() else "模型加载超时，请查看运行日志后重试。")

    def request(self, path: str, data: bytes | None = None, content_type: str | None = None, timeout: float = 90):
        headers = {"X-Desktop-Token": self.token}
        if content_type:
            headers["Content-Type"] = content_type
        with urlopen(Request(self.url + path, data=data, headers=headers), timeout=timeout) as response:
            return response.read()

    def stop(self) -> None:
        self.cancelled.set()
        with self._lock:
            if self.process and self.process.poll() is None:
                if self.url:
                    try:
                        self.request("/_desktop/shutdown", b"", timeout=2)
                    except Exception:
                        logging.exception("Graceful shutdown unavailable")
                try:
                    self.process.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    self.process.terminate()
                    try:
                        self.process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        self.process.kill()
                        self.process.wait(timeout=5)
            if self._log:
                self._log.close()
                self._log = None
            if self._temp:
                self._temp.cleanup()
                self._temp = None


def startup_html(error: str | None = None, log_dir: Path | None = None) -> str:
    title = "正在启动数匿云" if not error else "启动未完成"
    detail = "正在载入本地识别模型，首次启动可能需要稍等片刻。" if not error else html.escape(error)
    extra = "" if not error else f'<p class="path">日志位置：{html.escape(str(log_dir))}</p><p>关闭窗口后重新启动；如仍无法启动，请保留日志以便排查。</p>'
    return f'''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>{TITLE}</title>
    <style>body{{margin:0;background:#f5f8fa;color:#143944;font:16px "Microsoft YaHei",sans-serif;display:grid;place-items:center;height:100vh}}
    main{{text-align:center;max-width:640px;padding:40px}}svg{{width:74px;height:74px;color:#078486}}h1{{font-size:28px;margin:26px 0 14px}}
    p{{color:#677e87;font-size:14px;line-height:1.9}}.path{{word-break:break-all}}.loader{{height:3px;background:#dceceb;width:220px;margin:30px auto;overflow:hidden;border-radius:3px}}
    .loader:after{{content:"";display:block;height:100%;width:40%;background:#078486;animation:move 1.4s infinite}}@keyframes move{{from{{transform:translateX(-100%)}}to{{transform:translateX(350%)}}}}</style>
    <main><svg viewBox="0 0 64 64" fill="none"><path d="M32 5 54 14v18c0 14-22 26-22 26S10 46 10 32V14L32 5Z" stroke="currentColor" stroke-width="4"/><path d="m22 31 7 7 14-15" stroke="currentColor" stroke-width="4" stroke-linecap="round" stroke-linejoin="round"/></svg>
    <h1>{title}</h1><p>{detail}</p>{extra}{'' if error else '<div class="loader"></div><p>文档审查 · 数据脱敏 · 批量处理 · AI 助手<br>所有文件在本机处理</p>'}</main></html>'''


def multipart_upload(backend: Backend, path: str, name: str, payload: bytes) -> dict:
    boundary = "desktop-" + secrets.token_hex(12)
    body = (f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{name}"\r\n'
            'Content-Type: application/octet-stream\r\n\r\n').encode() + payload + f"\r\n--{boundary}--\r\n".encode()
    return json.loads(backend.request(path, body, f"multipart/form-data; boundary={boundary}"))


def smoke_backend(backend: Backend) -> dict:
    """Real packaged-runtime checks, using only synthetic data in the test profile."""
    capabilities = json.loads(backend.request("/api/v1/capabilities"))
    assert capabilities["ocr"]["available"], capabilities["ocr"]
    assert capabilities["ner"]["available"], capabilities["ner"]
    try:
        urlopen(backend.url + "/api/v1/capabilities", timeout=5)
        raise AssertionError("Unauthenticated access was accepted")
    except HTTPError as exc:
        assert exc.code == 403
    buffer = io.BytesIO()
    with ZipFile(buffer, "w") as archive:
        archive.writestr("[Content_Types].xml", '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>')
        archive.writestr("_rels/.rels", '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>')
        archive.writestr("word/document.xml", '<?xml version="1.0" encoding="UTF-8"?><w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>姓名：张三 手机：13800138000 地址：上海市浦东新区世纪大道100号</w:t></w:r></w:p></w:body></w:document>')
    doc = multipart_upload(backend, "/api/v1/files", "desktop-test.docx", buffer.getvalue())
    assert {"NAME", "PHONE", "ADDRESS"} <= {e["type"] for e in doc["entities"]}
    masked = backend.request(doc["downloads"]["masked"])
    with ZipFile(io.BytesIO(masked)) as archive:
        assert "138****8000" in archive.read("word/document.xml").decode()
    report = backend.request(doc["downloads"]["report"])
    assert len(report) > 100
    png = RESOURCES / "desktop_assets" / "ocr-smoke.png"
    if not png.exists():
        raise AssertionError("OCR verification fixture missing; run the desktop build first")
    image = multipart_upload(backend, "/api/v1/files", "desktop-test.png", png.read_bytes())
    assert {"NAME", "PHONE", "ADDRESS"} <= {e["type"] for e in image["entities"]}, image
    task = multipart_upload(backend, "/api/v1/structured/files", "desktop-test.csv", b"name,phone\nAlice,13800138000\nBob,13900139000\n")
    task_id = task["task_id"]
    backend.request(f"/api/v1/structured/tasks/{task_id}/execute",
                    json.dumps({"rules": [{"field": "phone", "algorithm": "mask", "keep_start": 3, "keep_end": 4}]}).encode(), "application/json")
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        result = json.loads(backend.request(f"/api/v1/structured/tasks/{task_id}"))
        if result["status"] == "completed":
            output = backend.request(f"/api/v1/structured/tasks/{task_id}/download")
            assert b"138****8000" in output
            break
        assert result["status"] != "failed", result
        time.sleep(0.1)
    else:
        raise AssertionError("Structured task timeout")
    return {"capabilities": capabilities, "session_protection": True,
            "docx_mask_and_download": True, "png_ocr_and_detection": True,
            "csv_mask_and_download": True, "backend_pid": backend.process.pid}


def main() -> int:
    parser = argparse.ArgumentParser(description="数匿云 Windows 桌面应用")
    parser.add_argument("--data-dir", type=Path, help="自定义本机用户数据目录")
    parser.add_argument("--smoke-test", type=Path, help="隐藏窗口自检并写入 JSON 结果")
    args = parser.parse_args()
    home = user_home(args.data_dir or (args.smoke_test.parent / "profile" if args.smoke_test else None))
    setup_logging(home)
    backend = Backend(home)
    result = {"version": VERSION, "ok": False}
    instance = None
    try:
        instance = DesktopInstance(home)
        if os.name == "nt":
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("ShuNiYun.Desktop.1")
        import webview
        webview.settings["ALLOW_DOWNLOADS"] = True
        webview.settings["ALLOW_FILE_URLS"] = False
        window = webview.create_window(TITLE, html=startup_html(), width=1360, height=900,
                    min_size=(1050, 700), background_color="#f5f8fa", text_select=True,
                    zoomable=True, hidden=bool(args.smoke_test), confirm_close=not bool(args.smoke_test))
        window.events.closed += backend.stop

        def initialize():
            try:
                url = backend.start()
                window.load_url(url + "/?desktop_session=" + backend.token)
                if args.smoke_test:
                    # The splash and redirect also emit loaded events; wait for the real DOM.
                    deadline = time.monotonic() + 40
                    while time.monotonic() < deadline:
                        state = window.evaluate_js('({title:document.title, modes:Array.from(document.querySelectorAll("[data-mode]")).map(x=>x.textContent), files:document.querySelectorAll("input[type=file]").length, ready:typeof window.lucide!=="undefined"})')
                        if state.get("files", 0) >= 3 and state.get("ready"):
                            break
                        time.sleep(0.2)
                    else:
                        raise AssertionError(f"Desktop page failed to load: {state}")
                    assert "数匿云" in state["title"]
                    assert all(mode in state["modes"] for mode in ("文档审查", "数据脱敏", "批量处理", "AI 助手"))
                    for mode in ("fpe", "batch", "ai", "document"):
                        state = window.evaluate_js(f'''document.querySelector('[data-mode="{mode}"]').click(); ({{active:document.querySelector('[data-mode="{mode}"]').classList.contains('active')}})''')
                        assert state["active"], mode
                    deadline = time.monotonic() + 15
                    while time.monotonic() < deadline:
                        engine_count = window.evaluate_js('document.querySelector("#engineCount").textContent')
                        if engine_count == "4/4 可用":
                            break
                        time.sleep(0.1)
                    assert engine_count == "4/4 可用", engine_count
                    result.update(smoke_backend(backend))
                    result.update({"ok": True, "native_window": True, "mode_navigation": True,
                                   "frontend_api_session": True, "downloads_enabled": webview.settings["ALLOW_DOWNLOADS"]})
                else:
                    result["ok"] = True
            except Exception as exc:
                logging.exception("Desktop initialization failed")
                result["error"] = str(exc)
                if not backend.cancelled.is_set():
                    window.load_html(startup_html(str(exc), home / "logs"))
            finally:
                if args.smoke_test:
                    window.destroy()

        icon = RESOURCES / "desktop_assets" / "app.ico"
        webview.start(initialize, gui="edgechromium", private_mode=True,
                      storage_path=str(home / "webview"), icon=str(icon) if icon.exists() else None,
                      localization={"global.quitConfirmation": "确定退出数匿云？正在处理的任务会中止，请先保存需要的结果。",
                                    "global.ok": "确定", "global.cancel": "取消", "global.quit": "退出",
                                    "global.saveFile": "保存文件", "windows.fileFilter.allFiles": "所有文件"})
    except Exception as exc:
        logging.exception("Desktop window failed")
        result["error"] = str(exc)
        if not args.smoke_test and os.name == "nt":
            ctypes.windll.user32.MessageBoxW(None,
                f"数匿云启动失败：{exc}\n\n请确认已安装 Microsoft Edge WebView2 Runtime 和 .NET Framework 4.8。\n日志：{home / 'logs'}", TITLE, 0x10)
    finally:
        backend.stop()
        if instance:
            instance.close()
        result["backend_stopped"] = not backend.process or backend.process.poll() is not None
        if args.smoke_test:
            args.smoke_test.parent.mkdir(parents=True, exist_ok=True)
            args.smoke_test.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    import multiprocessing
    multiprocessing.freeze_support()
    raise SystemExit(main())
