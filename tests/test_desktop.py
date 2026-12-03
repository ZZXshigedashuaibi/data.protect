from __future__ import annotations

import asyncio
import os
from pathlib import Path
import tempfile
import unittest

from desktop import DesktopInstance
from desktop_backend import COOKIE, DesktopSession


class DesktopSessionTests(unittest.TestCase):
    def setUp(self):
        self.token = "synthetic-test-token"
        self.origin = "http://127.0.0.1:12345"
        self.passed = False
        self.stopped = False

        async def app(scope, receive, send):
            self.passed = True
            await DesktopSession.respond(send, 200, b"ok")

        self.middleware = DesktopSession(app, self.token, self.origin, self.stop)

    def stop(self):
        self.stopped = True

    def request(self, path="/api/v1/capabilities", method="GET", headers=None, query=b""):
        messages = []

        async def send(message):
            messages.append(message)

        async def receive():
            return {"type": "http.request", "body": b""}

        scope = {"type": "http", "path": path, "method": method, "query_string": query,
                 "headers": [(b"host", b"127.0.0.1:12345"), *(headers or [])]}
        asyncio.run(self.middleware(scope, receive, send))
        return messages[0]

    def test_navigation_consumes_token_and_sets_http_only_cookie(self):
        response = self.request("/", query=f"desktop_session={self.token}".encode())
        self.assertEqual(response["status"], 303)
        headers = dict(response["headers"])
        self.assertEqual(headers[b"location"], b"/")
        self.assertIn(b"HttpOnly; SameSite=Strict", headers[b"set-cookie"])
        self.assertFalse(self.passed)
        self.assertEqual(self.request(headers=[(b"cookie", f"{COOKIE}={self.token}".encode())])["status"], 200)

    def test_missing_wrong_and_unicode_tokens_are_rejected(self):
        for headers in ([], [(b"cookie", b"shuniyun_desktop=wrong")], [(b"x-desktop-token", b"\xff")]):
            self.assertEqual(self.request(headers=headers)["status"], 403)
        self.assertEqual(self.request("/", query=b"desktop_session=%E4%B8%AD")["status"], 403)

    def test_cross_origin_and_rebound_host_are_rejected(self):
        for extra in ((b"origin", b"https://attacker.invalid"), (b"sec-fetch-site", b"cross-site"), (b"host", b"attacker.invalid")):
            self.assertEqual(self.request(method="POST", headers=[(b"x-desktop-token", self.token.encode()), extra])["status"], 403)
        self.assertFalse(self.passed)

    def test_shutdown_requires_launcher_header_and_valid_session(self):
        self.assertEqual(self.request("/_desktop/shutdown", "POST", [(b"cookie", f"{COOKIE}={self.token}".encode())])["status"], 403)
        self.assertFalse(self.stopped)
        self.assertEqual(self.request("/_desktop/shutdown", "POST", [(b"x-desktop-token", self.token.encode())])["status"], 200)
        self.assertTrue(self.stopped)


@unittest.skipUnless(os.name == "nt", "Windows desktop instance locking")
class DesktopInstanceTests(unittest.TestCase):
    def test_profile_is_exclusive_and_released_after_close(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            first = DesktopInstance(home)
            try:
                with self.assertRaisesRegex(RuntimeError, "已在运行"):
                    DesktopInstance(home)
                separate = DesktopInstance(home / "another-profile")
                separate.close()
            finally:
                first.close()
            restarted = DesktopInstance(home)
            restarted.close()


if __name__ == "__main__":
    unittest.main()
