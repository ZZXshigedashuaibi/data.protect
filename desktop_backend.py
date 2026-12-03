"""Private loopback server owned by one desktop window, never a public service."""
from __future__ import annotations

import argparse
import asyncio
import ctypes
import hmac
import json
import os
from pathlib import Path
import socket
import sys
import threading
import time
from urllib.parse import parse_qs

COOKIE = "shuniyun_desktop"
# The bundled runtime uses an isolated ._pth; add only our own application code.
sys.path.insert(0, str(Path(__file__).resolve().parent))


class DesktopSession:
    """Authenticate navigation, downloads and API calls without a JS/native bridge."""

    def __init__(self, app, token: str, origin: str, shutdown):
        self.app, self.token, self.origin, self.shutdown = app, token, origin, shutdown

    def matches(self, value: str) -> bool:
        return hmac.compare_digest(value.encode("utf-8"), self.token.encode("ascii"))

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = dict(scope.get("headers", []))
        host = headers.get(b"host", b"").decode("latin1")
        if host != self.origin.removeprefix("http://"):
            await self.respond(send, 403, b"Invalid host")
            return
        supplied = headers.get(b"x-desktop-token", b"").decode("latin1")
        cookies = headers.get(b"cookie", b"").decode("latin1")
        cookie_token = next((c.strip().partition("=")[2] for c in cookies.split(";")
                             if c.strip().partition("=")[0] == COOKIE), "")
        authorized = any(self.matches(value) for value in (supplied, cookie_token))
        # Consume the one-time navigation URL before any scripts or resources load.
        query_token = parse_qs(scope.get("query_string", b"").decode("ascii", "ignore")).get("desktop_session", [""])[0]
        if scope["path"] == "/" and scope["method"] == "GET" and self.matches(query_token):
            await self.respond(send, 303, b"", [(b"location", b"/"),
                (b"set-cookie", f"{COOKIE}={self.token}; HttpOnly; SameSite=Strict; Path=/".encode()),
                (b"cache-control", b"no-store")])
            return
        if not authorized:
            await self.respond(send, 403, b"Desktop session required")
            return
        origin = headers.get(b"origin", b"").decode("latin1")
        if origin and origin != self.origin:
            await self.respond(send, 403, b"Cross-origin request blocked")
            return
        if headers.get(b"sec-fetch-site") == b"cross-site":
            await self.respond(send, 403, b"Cross-site request blocked")
            return
        if scope["path"] == "/_desktop/shutdown" and scope["method"] == "POST":
            # A page cookie alone cannot shut down the service.
            if not self.matches(supplied):
                await self.respond(send, 403, b"Launcher token required")
                return
            await self.respond(send, 200, b"{}")
            self.shutdown()
            return
        await self.app(scope, receive, send)

    @staticmethod
    async def respond(send, status, body, headers=None):
        await send({"type": "http.response.start", "status": status,
                    "headers": [(b"content-type", b"text/plain; charset=utf-8"), *(headers or [])]})
        await send({"type": "http.response.body", "body": body})


def watch_parent(pid: int, server) -> None:
    """Exit even if the window process crashes or is killed in Task Manager."""
    if os.name != "nt":
        return
    from ctypes import wintypes
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel.OpenProcess(0x00100000, False, pid)
    if not handle:
        server.should_exit = True
        return
    try:
        while not server.should_exit:
            if kernel.WaitForSingleObject(handle, 500) != 258:  # WAIT_TIMEOUT
                server.should_exit = True
                # A synchronous model call can hold up graceful shutdown. An
                # orphan must not retain documents and resources indefinitely.
                time.sleep(10)
                os._exit(0)
                return
    finally:
        kernel.CloseHandle(handle)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--state", required=True, type=Path)
    parser.add_argument("--parent-pid", required=True, type=int)
    args = parser.parse_args()
    token = os.environ.pop("SHUNIYUN_DESKTOP_TOKEN")
    import uvicorn
    from app.main import app

    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind(("127.0.0.1", 0))
    listener.listen(128)
    port = listener.getsockname()[1]
    origin = f"http://127.0.0.1:{port}"
    config = uvicorn.Config(app, host="127.0.0.1", port=port, access_log=False,
                            loop="asyncio", http="h11", ws="none", log_level="warning")
    server = uvicorn.Server(config)
    config.app = DesktopSession(app, token, origin, lambda: setattr(server, "should_exit", True))

    def ready():
        while not server.started and not server.should_exit:
            time.sleep(0.05)
        if server.started:
            temporary = args.state.with_suffix(".tmp")
            temporary.write_text(json.dumps({"url": origin, "pid": os.getpid()}), encoding="utf-8")
            temporary.replace(args.state)

    threading.Thread(target=watch_parent, args=(args.parent_pid, server), daemon=True).start()
    threading.Thread(target=ready, daemon=True).start()
    try:
        asyncio.run(server.serve(sockets=[listener]))
    finally:
        listener.close()


if __name__ == "__main__":
    main()
