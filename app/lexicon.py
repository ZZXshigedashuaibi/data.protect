from __future__ import annotations

import json
import os
import re
import threading
from datetime import datetime, timezone
from pathlib import Path

from .config import DATA_DIR


class LexiconError(ValueError):
    pass


LEXICON_PATH = DATA_DIR / "lexicon.json"
MAX_TERMS = 1000
MAX_TERM_LENGTH = 80
_lock = threading.RLock()


def _empty() -> dict:
    return {"version": 1, "whitelist": [], "blacklist": [], "updated_at": None}


def _term(value: str) -> str:
    term = value.strip()
    if not term or len(term) > MAX_TERM_LENGTH or any(char in term for char in "\r\n\0"):
        raise LexiconError(f"词条需为 1–{MAX_TERM_LENGTH} 个非换行字符")
    return term


def _kind(kind: str) -> str:
    if kind not in {"whitelist", "blacklist"}:
        raise LexiconError("词库类型必须是 whitelist 或 blacklist")
    return kind


def _read() -> dict:
    if not LEXICON_PATH.exists():
        return _empty()
    data = json.loads(LEXICON_PATH.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise LexiconError("词库配置格式错误")
    return data


def load_lexicon() -> dict:
    with _lock:
        data = _read()
        return {**data, "whitelist": list(data["whitelist"]), "blacklist": list(data["blacklist"])}


def _write(data: dict) -> dict:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    data["updated_at"] = datetime.now(timezone.utc).isoformat()
    temp = LEXICON_PATH.with_suffix(".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temp, LEXICON_PATH)
    return data


def add_terms(kind: str, values: list[str]) -> dict:
    kind = _kind(kind)
    if not values:
        raise LexiconError("没有可导入的词条")
    terms = [_term(value) for value in values]
    with _lock:
        data = _read()
        data[kind] = list(dict.fromkeys([*data[kind], *terms]))
        if len(data[kind]) > MAX_TERMS:
            raise LexiconError(f"每类词库最多 {MAX_TERMS} 条")
        return _write(data)


def delete_term(kind: str, value: str) -> dict:
    kind = _kind(kind)
    term = _term(value)
    with _lock:
        data = _read()
        if term not in data[kind]:
            raise LexiconError("词条不存在")
        data[kind].remove(term)
        return _write(data)


def replace_lexicon(payload: dict) -> dict:
    if not isinstance(payload, dict):
        raise LexiconError("配置必须是 JSON 对象")
    data = _empty()
    for kind in ("whitelist", "blacklist"):
        values = payload.get(kind)
        if not isinstance(values, list) or any(not isinstance(value, str) for value in values):
            raise LexiconError(f"{kind} 必须是字符串数组")
        data[kind] = list(dict.fromkeys(_term(value) for value in values))
        if len(data[kind]) > MAX_TERMS:
            raise LexiconError(f"每类词库最多 {MAX_TERMS} 条")
    with _lock:
        return _write(data)


class LexiconPolicy:
    def __init__(self, snapshot: dict) -> None:
        self.snapshot = snapshot
        self.whitelist = self._pattern(snapshot["whitelist"])
        self.blacklist = self._pattern(snapshot["blacklist"])

    @staticmethod
    def _pattern(terms: list[str]) -> re.Pattern | None:
        if not terms:
            return None
        choices = "|".join(re.escape(term) for term in sorted(terms, key=lambda item: (-len(item), item)))
        return re.compile(f"(?=({choices}))")

    def white_spans(self, text: str) -> list[tuple[int, int]]:
        return [match.span(1) for match in self.whitelist.finditer(text)] if self.whitelist else []

    def black_spans(self, text: str, whites: list[tuple[int, int]] | None = None) -> list[tuple[int, int]]:
        if not self.blacklist:
            return []
        whites = self.white_spans(text) if whites is None else whites
        return [match.span(1) for match in self.blacklist.finditer(text)
                if not overlaps(match.span(1), whites)]

    def force_mask(self, text: str, whites: list[tuple[int, int]] | None = None) -> str:
        spans = self.black_spans(text, whites)
        if not spans:
            return text
        chars = list(text)
        for start, end in spans:
            chars[start:end] = "*" * (end - start)
        return "".join(chars)

    @staticmethod
    def mask_except_white(text: str, whites: list[tuple[int, int]]) -> str:
        protected = [False] * len(text)
        for start, end in whites:
            protected[start:end] = [True] * (end - start)
        return "".join(char if protected[index] else "*" for index, char in enumerate(text))


def overlaps(span: tuple[int, int], others: list[tuple[int, int]]) -> bool:
    return any(span[0] < end and span[1] > start for start, end in others)
