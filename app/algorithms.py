from __future__ import annotations

import base64
import binascii
import hashlib
import os

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes


class TransformError(ValueError):
    pass


ENCRYPTION_ALGORITHMS = {"aes-128", "sm4"}
SUPPORTED_ALGORITHMS = {"ff3-1", "aes-128", "sm4", "sha-256", "mask"}


def _block_algorithm(name: str, key: bytes):
    if len(key) != 16:
        raise TransformError("AES-128 和 SM4 均需要 16 字节密钥")
    return algorithms.AES(key) if name == "aes-128" else algorithms.SM4(key)


def encrypt_authenticated(value: str, key: bytes, algorithm: str, binding: str) -> str:
    if algorithm not in ENCRYPTION_ALGORITHMS:
        raise TransformError("不支持的加密算法")
    nonce = os.urandom(12)
    encryptor = Cipher(_block_algorithm(algorithm, key), modes.GCM(nonce)).encryptor()
    encryptor.authenticate_additional_data(binding.encode("utf-8"))
    ciphertext = encryptor.update(value.encode("utf-8")) + encryptor.finalize()
    payload = base64.urlsafe_b64encode(nonce + ciphertext + encryptor.tag).decode("ascii")
    return f"{algorithm}:gcm:{payload}"


def decrypt_authenticated(value: str, key: bytes, algorithm: str, binding: str) -> str:
    if algorithm not in ENCRYPTION_ALGORITHMS:
        raise TransformError("不支持的解密算法")
    try:
        prefix, mode, encoded = value.split(":", 2)
        if prefix != algorithm or mode != "gcm":
            raise TransformError("密文算法标识不匹配")
        payload = base64.b64decode(encoded, altchars=b"-_", validate=True)
        if len(payload) < 28:
            raise TransformError("密文不完整")
        nonce, ciphertext, tag = payload[:12], payload[12:-16], payload[-16:]
        decryptor = Cipher(_block_algorithm(algorithm, key), modes.GCM(nonce, tag)).decryptor()
        decryptor.authenticate_additional_data(binding.encode("utf-8"))
        return (decryptor.update(ciphertext) + decryptor.finalize()).decode("utf-8")
    except (ValueError, binascii.Error, InvalidTag, UnicodeError) as exc:
        raise TransformError("密钥、字段绑定或密文校验失败") from exc


def salted_sha256(value: str) -> str:
    salt = os.urandom(16)
    digest = hashlib.sha256(salt + value.encode("utf-8")).hexdigest()
    return f"sha256:{salt.hex()}:{digest}"


def mask_value(value: str, keep_start: int = 0, keep_end: int = 0, mask_char: str = "*") -> str:
    if not 0 <= keep_start <= 32 or not 0 <= keep_end <= 32:
        raise TransformError("Mask 首尾保留字符数必须在 0 到 32 之间")
    if len(mask_char) != 1 or not mask_char.isprintable():
        raise TransformError("Mask 遮盖字符必须是单个可打印字符")
    if keep_start + keep_end >= len(value):
        return mask_char * len(value)
    tail = value[-keep_end:] if keep_end else ""
    return value[:keep_start] + mask_char * (len(value) - keep_start - keep_end) + tail
