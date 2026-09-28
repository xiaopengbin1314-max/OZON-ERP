"""可逆加密：用于需要回显的敏感字段（如采集器令牌）。

基于 SECRET_KEY 派生密钥 + HMAC-SHA256 密钥流 XOR。仅标准库。
格式：``enc$v1$<nonce_hex>$<ciphertext_hex>``
"""
from __future__ import annotations

import hashlib
import hmac
import os

from .config import secret_key

_ITERATIONS = 100_000
_KEY_LEN = 32


def _key() -> bytes:
    return hashlib.pbkdf2_hmac("sha256", secret_key().encode("utf-8"),
                               b"geekozon-selection-token", _ITERATIONS, dklen=_KEY_LEN)


def _xor(data: bytes, key: bytes, nonce: bytes) -> bytes:
    out = bytearray()
    counter = 0
    while len(out) < len(data):
        block = hmac.new(key, nonce + counter.to_bytes(8, "big"), hashlib.sha256).digest()
        chunk = data[len(out):len(out) + 32]
        out.extend(b ^ k for b, k in zip(chunk, block))
        counter += 1
    return bytes(out)


def encrypt(plaintext: str) -> str:
    if not plaintext:
        return ""
    if plaintext.startswith("enc$v1$"):
        return plaintext
    nonce = os.urandom(16)
    return f"enc$v1${nonce.hex()}${_xor(plaintext.encode('utf-8'), _key(), nonce).hex()}"


def decrypt(stored: str) -> str:
    if not stored:
        return ""
    stored = str(stored)
    if not stored.startswith("enc$v1$"):
        return stored  # 兼容明文
    try:
        _, ver, nonce_hex, cipher_hex = stored.split("$", 3)
        if ver != "v1":
            return ""
        return _xor(bytes.fromhex(cipher_hex), _key(), bytes.fromhex(nonce_hex)).decode("utf-8")
    except (ValueError, TypeError):
        return ""
