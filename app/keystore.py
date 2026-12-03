from __future__ import annotations

import base64
import os
import secrets
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

from cryptography.fernet import Fernet, InvalidToken

from .config import KEYSTORE_DIR


class KeyStoreError(ValueError):
    pass


class KeyStore:
    def __init__(self, root: Path = KEYSTORE_DIR) -> None:
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True)
        self.db_path = root / "keys.db"
        self.master_path = root / "master.key"
        self._fernet = Fernet(self._load_master_key())
        self._initialize()

    def _load_master_key(self) -> bytes:
        configured = os.getenv("FPE_MASTER_KEY")
        if configured:
            key = configured.encode("ascii")
        elif self.master_path.exists():
            key = self.master_path.read_bytes().strip()
        else:
            key = Fernet.generate_key()
            self.master_path.write_bytes(key)
            try:
                os.chmod(self.master_path, 0o600)
            except OSError:
                pass
        try:
            Fernet(key)
        except (ValueError, TypeError) as exc:
            raise KeyStoreError("FPE_MASTER_KEY 不是有效的 Fernet 主密钥") from exc
        return key

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(self.db_path, timeout=20)
        connection.row_factory = sqlite3.Row
        try:
            yield connection
            connection.commit()
        finally:
            connection.close()

    def _initialize(self) -> None:
        with self._connect() as db:
            db.execute(
                """CREATE TABLE IF NOT EXISTS fpe_keys (
                    id TEXT PRIMARY KEY,
                    task_id TEXT NOT NULL,
                    field_name TEXT NOT NULL,
                    wrapped_key BLOB,
                    active INTEGER NOT NULL,
                    created_at TEXT NOT NULL,
                    destroyed_at TEXT
                )"""
            )
            db.execute("CREATE INDEX IF NOT EXISTS key_binding ON fpe_keys(task_id, field_name, active)")

    def generate(self, task_id: str, field_name: str) -> str:
        key_id = uuid.uuid4().hex
        wrapped = self._fernet.encrypt(secrets.token_bytes(16))
        created = datetime.now(timezone.utc).isoformat()
        with self._connect() as db:
            db.execute(
                "INSERT INTO fpe_keys VALUES (?, ?, ?, ?, 1, ?, NULL)",
                (key_id, task_id, field_name, wrapped, created),
            )
        return key_id

    def get(self, key_id: str, task_id: str, field_name: str) -> bytes:
        with self._connect() as db:
            row = db.execute(
                "SELECT wrapped_key, active, task_id, field_name FROM fpe_keys WHERE id = ?", (key_id,)
            ).fetchone()
        if not row or not row["active"] or row["task_id"] != task_id or row["field_name"] != field_name:
            raise KeyStoreError("密钥不存在、已失效或与任务字段不匹配")
        try:
            key = self._fernet.decrypt(row["wrapped_key"])
        except InvalidToken as exc:
            raise KeyStoreError("密钥材料无法解封") from exc
        if len(key) != 16:
            raise KeyStoreError("密钥材料不是 AES-128")
        return key

    def destroy(self, key_id: str) -> None:
        with self._connect() as db:
            db.execute(
                "UPDATE fpe_keys SET wrapped_key = NULL, active = 0, destroyed_at = ? WHERE id = ?",
                (datetime.now(timezone.utc).isoformat(), key_id),
            )

    def rotate(self, key_id: str) -> str:
        with self._connect() as db:
            row = db.execute("SELECT task_id, field_name, active FROM fpe_keys WHERE id = ?", (key_id,)).fetchone()
        if not row or not row["active"]:
            raise KeyStoreError("旧密钥不存在或已经失效")
        self.destroy(key_id)
        return self.generate(row["task_id"], row["field_name"])

    def binding(self, key_id: str) -> tuple[str, str]:
        with self._connect() as db:
            row = db.execute("SELECT task_id, field_name FROM fpe_keys WHERE id = ?", (key_id,)).fetchone()
        if not row:
            raise KeyStoreError("密钥不存在")
        return row["task_id"], row["field_name"]

    def protect(self, value: str) -> str:
        return self._fernet.encrypt(value.encode("utf-8")).decode("ascii")

    def reveal(self, value: str) -> str:
        try:
            return self._fernet.decrypt(value.encode("ascii")).decode("utf-8")
        except InvalidToken as exc:
            raise KeyStoreError("加密配置无法解封") from exc


_store: KeyStore | None = None


def get_keystore() -> KeyStore:
    global _store
    if _store is None:
        _store = KeyStore()
    return _store
