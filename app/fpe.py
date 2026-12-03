from __future__ import annotations

import hashlib
import hmac
import math
import re
from dataclasses import dataclass

from ff3 import FF3Cipher


class FPEError(ValueError):
    pass


@dataclass(frozen=True)
class FPEEnvelope:
    value: str
    integrity_tag: str


ALPHABETS = {"digit": "0123456789", "letter": "abcdefghijklmnopqrstuvwxyz"}


def validate_tweak(tweak: str) -> str:
    value = tweak.strip().upper()
    if not re.fullmatch(r"[0-9A-F]{14}", value):
        raise FPEError("FF3-1 tweak 必须是 14 位十六进制字符串（56 bit）")
    return value


def validate_key(key: bytes) -> None:
    if len(key) != 16:
        raise FPEError("FF3-1 本应用仅允许 AES-128（16 字节）密钥")


def _character_class(char: str) -> str | None:
    if "0" <= char <= "9":
        return "digit"
    if "a" <= char <= "z" or "A" <= char <= "Z":
        return "letter"
    return None


def _chunks(length: int, minimum: int, maximum: int) -> list[tuple[int, int]]:
    if length < minimum:
        return []
    count = math.ceil(length / maximum)
    while count > 1 and length // count < minimum:
        count -= 1
    base, extra = divmod(length, count)
    result: list[tuple[int, int]] = []
    offset = 0
    for index in range(count):
        size = base + (1 if index < extra else 0)
        result.append((offset, offset + size))
        offset += size
    return result


class FF31FormatCipher:
    """Strict-format FF3-1 using AES-128 and a detached integrity tag.

    Alphanumeric positions are partitioned into digit and letter domains. Letter
    case is restored at every original position and punctuation is unchanged.
    Groups below FF3-1's one-million-value minimum domain are left unchanged; a
    value is rejected when no group can be safely encrypted.
    """

    def __init__(self) -> None:
        self._ciphers: dict[tuple[bytes, str, str], FF3Cipher] = {}

    def _cipher(self, key: bytes, tweak: str, alphabet: str) -> FF3Cipher:
        cache_key = (key, tweak, alphabet)
        cipher = self._ciphers.get(cache_key)
        if cipher is None:
            cipher = FF3Cipher.withCustomAlphabet(key.hex().upper(), tweak, alphabet)
            self._ciphers[cache_key] = cipher
        return cipher

    def _transform(self, value: str, key: bytes, tweak: str, radix: str | int, decrypt: bool) -> str:
        validate_key(key)
        tweak = validate_tweak(tweak)
        radix_value = str(radix).lower()
        if radix_value not in {"auto", "10", "26"}:
            raise FPEError("严格保格式模式的 radix 仅支持 auto、10 或 26")
        if not isinstance(value, str) or not value:
            raise FPEError("待处理值不能为空")

        email_at = value.rfind("@")
        protected_from = email_at if email_at > 0 else len(value)
        target = value[:protected_from]
        suffix = value[protected_from:]

        positions: dict[str, list[int]] = {name: [] for name in ALPHABETS}
        for index, char in enumerate(target):
            name = _character_class(char)
            if name:
                positions[name].append(index)
            elif char.isalnum():
                raise FPEError("FF3-1 严格格式模式当前仅支持 ASCII 数字和英文字母")

        if radix_value == "10" and positions["letter"]:
            # The terminal X/x of an 18-character PRC ID is a fixed check-code marker.
            is_id = len(target) == 18 and target[:-1].isdigit() and target[-1] in "Xx"
            if not is_id:
                raise FPEError("radix=10 的字段不能包含普通字母")
            positions["letter"].remove(17)
        if radix_value == "26" and positions["digit"]:
            raise FPEError("radix=26 的字段不能包含数字")

        output = list(target)
        transformed_groups = 0
        for name, indexes in positions.items():
            if not indexes:
                continue
            alphabet = ALPHABETS[name]
            cipher = self._cipher(key, tweak, alphabet)
            spans = _chunks(len(indexes), cipher.minLen, cipher.maxLen)
            if not spans:
                continue
            original = "".join(target[index].lower() for index in indexes)
            for start, end in spans:
                chunk = original[start:end]
                changed = cipher.decrypt(chunk) if decrypt else cipher.encrypt(chunk)
                for position, char in zip(indexes[start:end], changed):
                    output[position] = char.upper() if target[position].isupper() else char
            transformed_groups += 1

        if transformed_groups == 0:
            raise FPEError("字段有效加密域小于 1,000,000，无法安全执行 FF3-1")
        return "".join(output) + suffix

    @staticmethod
    def _tag(key: bytes, binding: str, tweak: str, ciphertext: str, plaintext: str) -> str:
        payload = "\x1f".join((binding, validate_tweak(tweak), ciphertext, plaintext)).encode("utf-8")
        return hmac.new(key, payload, hashlib.sha256).hexdigest()

    def encrypt(self, value: str, key: bytes, tweak: str, radix: str | int = "auto") -> str:
        return self._transform(value, key, tweak, radix, False)

    def decrypt(self, value: str, key: bytes, tweak: str, radix: str | int = "auto") -> str:
        return self._transform(value, key, tweak, radix, True)

    def encrypt_authenticated(
        self, value: str, key: bytes, tweak: str, radix: str | int = "auto", binding: str = ""
    ) -> FPEEnvelope:
        encrypted = self.encrypt(value, key, tweak, radix)
        return FPEEnvelope(encrypted, self._tag(key, binding, tweak, encrypted, value))

    def decrypt_authenticated(
        self,
        value: str,
        key: bytes,
        tweak: str,
        integrity_tag: str,
        radix: str | int = "auto",
        binding: str = "",
    ) -> str:
        plaintext = self.decrypt(value, key, tweak, radix)
        expected = self._tag(key, binding, tweak, value, plaintext)
        if not hmac.compare_digest(expected, integrity_tag):
            raise FPEError("密钥、tweak 或完整性校验失败")
        return plaintext
