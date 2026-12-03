"""Build a portable Windows x64 app with an isolated, offline AI runtime.

Run with the project's .venv Python. No business data or existing keys are copied.
The heavyweight backend remains ordinary Python to preserve Paddle/Torch DLL and
dynamic-import compatibility; only the native desktop launcher is frozen.
"""
from __future__ import annotations

import argparse
import hashlib
from importlib import metadata
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import zipfile

ROOT = Path(__file__).resolve().parent.parent


def ignore_cache(directory, names):
    return {name for name in names if name in {"__pycache__", ".pytest_cache", ".git", ".locks", "blobs"}
            or name.endswith((".pyc", ".pyo"))}


def assets() -> Path:
    from PIL import Image, ImageDraw, ImageFont
    target = ROOT / "desktop_assets"
    target.mkdir(exist_ok=True)
    icon = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
    draw = ImageDraw.Draw(icon)
    draw.rounded_rectangle((6, 6, 250, 250), radius=54, fill="#087f82")
    draw.polygon([(128, 42), (201, 72), (196, 141), (172, 181), (128, 214), (84, 181), (60, 141), (55, 72)], fill="#ffffff")
    draw.line([(88, 126), (116, 154), (169, 99)], fill="#087f82", width=17, joint="curve")
    icon.save(target / "app.ico", sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    image = Image.new("RGB", (1900, 150), "white")
    font = ImageFont.truetype("C:/Windows/Fonts/msyh.ttc", 42)
    ImageDraw.Draw(image).text((35, 38), "姓名：张三  手机：13800138000  地址：上海市浦东新区世纪大道100号", font=font, fill="black")
    image.save(target / "ocr-smoke.png")
    return target


def copy_runtime(destination: Path) -> None:
    base = Path(sys.base_prefix)
    destination.mkdir(parents=True)
    for pattern in ("python.exe", "pythonw.exe", "python*.dll", "vcruntime*.dll", "LICENSE.txt"):
        for source in base.glob(pattern):
            shutil.copy2(source, destination / source.name)
    shutil.copytree(base / "DLLs", destination / "DLLs", ignore=ignore_cache)
    # A portable isolated runtime avoids host Python installations, user packages,
    # registry paths and environment-dependent imports.
    with zipfile.ZipFile(destination / "python311.zip", "w", zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        for source in (base / "Lib").rglob("*"):
            relative = source.relative_to(base / "Lib")
            if not source.is_file() or set(relative.parts) & {"site-packages", "__pycache__", "test", "tests", "idlelib", "tkinter", "ensurepip", "venv"}:
                continue
            if source.suffix in {".py", ".txt", ".json", ".pem"}:
                archive.write(source, relative.as_posix())
    (destination / "python311._pth").write_text("python311.zip\n.\nDLLs\nLib/site-packages\nimport site\n", encoding="utf-8")
    packages = Path(sys.prefix) / "Lib" / "site-packages"
    excluded = {"pip", "PyInstaller", "_pyinstaller_hooks_contrib", "altgraph", "ordlookup", "win32ctypes",
                "webview", "pythonnet", "clr_loader", "proxy_tools", "__pycache__"}
    excluded_prefixes = ("pip-", "pyinstaller-", "pyinstaller_hooks_contrib-", "altgraph-", "pefile-",
                         "pywin32_ctypes-", "pywebview-", "pythonnet-", "clr_loader-", "proxy_tools-")
    vendor = destination / "Lib" / "site-packages"
    vendor.mkdir(parents=True)
    for source in packages.iterdir():
        if source.name in excluded or source.name.startswith(excluded_prefixes) or source.suffix in {".pyc", ".pth"}:
            continue
        target = vendor / source.name
        if source.is_dir():
            shutil.copytree(source, target, ignore=ignore_cache)
        else:
            shutil.copy2(source, target)


def archive_bundle(output: Path) -> Path:
    bundle = output / "ShuNiYun-Desktop"
    if {path.name for path in (bundle / "backend" / "data").iterdir()} != {"models"}:
        raise RuntimeError("安装包数据目录仅允许包含离线模型。")
    archive_path = Path(shutil.make_archive(str(output / "数匿云-Windows-x64"), "zip", root_dir=output, base_dir=bundle.name))
    with zipfile.ZipFile(archive_path) as archive:
        bad_file = archive.testzip()
        if bad_file:
            raise RuntimeError(f"压缩包校验失败：{bad_file}")
    with archive_path.open("rb") as stream:
        checksum = hashlib.file_digest(stream, "sha256").hexdigest()
    archive_path.with_suffix(".zip.sha256").write_text(f"{checksum}  {archive_path.name}\n", encoding="utf-8")
    return archive_path


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=ROOT / "dist")
    parser.add_argument("--skip-zip", action="store_true")
    args = parser.parse_args()
    if os.name != "nt" or sys.version_info[:2] != (3, 11):
        raise SystemExit("请在 Windows x64 / Python 3.11 项目虚拟环境中构建。")
    output = args.output.resolve()
    bundle = output / "ShuNiYun-Desktop"
    if bundle.exists():
        raise SystemExit(f"输出目录已存在，请选择新的 --output，避免覆盖：{bundle}")
    model_root = ROOT / "data" / "models"
    required = [model_root / "huggingface" / "hub", model_root / "paddleocr" / "whl"]
    if not all(path.is_dir() for path in required):
        raise SystemExit("缺少离线 OCR/NER 模型，请先启动并完成 AI 自检。")
    asset_dir = assets()
    work = ROOT / "build" / "desktop"
    work.mkdir(parents=True, exist_ok=True)
    # Do not let optional webview platforms pull AI, Qt or developer tooling into
    # the launcher. The backend has its own complete runtime below.
    excluded = ["torch", "paddle", "paddleocr", "transformers", "numpy", "scipy", "pandas", "matplotlib",
                "PySide6", "PySide2", "PyQt5", "PyQt6", "tkinter", "webview.platforms.qt", "webview.platforms.gtk",
                "webview.platforms.cocoa", "webview.platforms.android", "webview.platforms.cef", "IPython", "pytest"]
    command = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--windowed", "--onedir",
               "--name", "数匿云", "--icon", str(asset_dir / "app.ico"),
               "--add-data", f"{asset_dir}{os.pathsep}desktop_assets", "--distpath", str(output / "launcher"),
               "--workpath", str(work / "freeze"), "--specpath", str(work),
               "--hidden-import", "webview.platforms.edgechromium", "--hidden-import", "webview.platforms.winforms"]
    for name in excluded:
        command.extend(["--exclude-module", name])
    command.append(str(ROOT / "desktop.py"))
    print("[1/4] Building native window...", flush=True)
    subprocess.run(command, cwd=ROOT, check=True)
    shutil.move(str(output / "launcher" / "数匿云"), bundle)
    print("[2/4] Bundling independent Python and AI libraries...", flush=True)
    copy_runtime(bundle / "runtime")
    print("[3/4] Bundling application and offline models...", flush=True)
    backend = bundle / "backend"
    backend.mkdir()
    shutil.copytree(ROOT / "app", backend / "app", ignore=ignore_cache)
    shutil.copytree(ROOT / "static", backend / "static", ignore=ignore_cache)
    shutil.copy2(ROOT / "desktop_backend.py", backend / "desktop_backend.py")
    # Explicit allowlist: never copy data/jobs, lexicons, master.key or keys.db.
    shutil.copytree(model_root, backend / "data" / "models", ignore=ignore_cache)
    shutil.copy2(ROOT / "docs" / "桌面版使用说明.md", bundle / "使用说明.md")
    distributions = sorted(({"name": d.metadata["Name"], "version": d.version,
                             "license": d.metadata.get("License-Expression") or d.metadata.get("License") or "See package metadata"}
                            for d in metadata.distributions()), key=lambda d: d["name"].lower())
    (bundle / "THIRD_PARTY_COMPONENTS.json").write_text(json.dumps(distributions, ensure_ascii=False, indent=2), encoding="utf-8")
    (bundle / "build-info.json").write_text(json.dumps({"product": "数匿云", "version": "1.0.0", "platform": "Windows x64",
        "python": sys.version, "offline_models": True, "contains_user_data": False}, ensure_ascii=False, indent=2), encoding="utf-8")
    print("[4/4] Creating portable archive...", flush=True)
    if not args.skip_zip:
        archive_bundle(output)
    print(f"Desktop application: {bundle / '数匿云.exe'}", flush=True)


if __name__ == "__main__":
    main()
