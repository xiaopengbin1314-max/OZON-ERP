"""安全工具：密码哈希与敏感字段可逆加密（仅标准库）。

自旧 utils/security.py 平移，加密主密钥改由新底盘 config.secret_key() 提供
（GEEKOZON_SECRET_KEY，自动生成并持久化到 backend/.env）。密文格式与旧版
完全一致："enc$v1$<nonce_hex>$<ciphertext_hex>"。
"""
from __future__ import annotations

import hashlib
import hmac
import os
import secrets

_PBKDF2_ITERATIONS = 200_000
_KEY_LEN = 32


def _get_encryption_key() -> bytes:
    from ..core.config import secret_key

    secret = secret_key()
    if not secret:
        raise RuntimeError("SECRET_KEY 未配置，无法派生加密密钥")
    return hashlib.pbkdf2_hmac(
        "sha256", secret.encode("utf-8"), b"geekozon-enc-salt", _PBKDF2_ITERATIONS, dklen=_KEY_LEN
    )


# ============ 密码哈希 ============


def hash_password(password: str | None) -> str:
    password = password or ""
    salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), bytes.fromhex(salt), _PBKDF2_ITERATIONS, dklen=_KEY_LEN
    )
    return f"pbkdf2${_PBKDF2_ITERATIONS}${salt}${dk.hex()}"


def verify_password(password: str | None, stored: str | None) -> bool:
    if not stored:
        return False
    stored = str(stored)

    if stored.startswith("pbkdf2$"):
        try:
            _, iter_str, salt, hash_hex = stored.split("$", 3)
            iterations = int(iter_str)
            dk = hashlib.pbkdf2_hmac(
                "sha256",
                (password or "").encode("utf-8"),
                bytes.fromhex(salt),
                iterations,
                dklen=_KEY_LEN,
            )
            return hmac.compare_digest(dk.hex(), hash_hex)
        except (ValueError, TypeError):
            return False

    # 旧格式：裸 SHA-256，向后兼容
    if len(stored) == 64 and all(c in "0123456789abcdef" for c in stored.lower()):
        legacy_hash = hashlib.sha256((password or "").encode("utf-8")).hexdigest()
        return hmac.compare_digest(legacy_hash, stored)

    return False


def needs_rehash(stored: str | None) -> bool:
    return not str(stored or "").startswith("pbkdf2$")


# ============ 敏感字段可逆加密 ============


def _xor_crypt(data_bytes: bytes, key: bytes, nonce: bytes) -> bytes:
    out = bytearray()
    counter = 0
    while len(out) < len(data_bytes):
        block = hmac.new(key, nonce + counter.to_bytes(8, "big"), hashlib.sha256).digest()
        chunk = data_bytes[len(out) : len(out) + 32]
        out.extend(b ^ k for b, k in zip(chunk, block))
        counter += 1
    return bytes(out)


def encrypt_secret(plaintext: str | None) -> str | None:
    if plaintext is None or plaintext == "":
        return plaintext
    if isinstance(plaintext, str) and plaintext.startswith("enc$v1$"):
        return plaintext

    key = _get_encryption_key()
    nonce = os.urandom(16)
    data = plaintext.encode("utf-8") if isinstance(plaintext, str) else bytes(plaintext)
    cipher = _xor_crypt(data, key, nonce)
    return f"enc$v1${nonce.hex()}${cipher.hex()}"


def decrypt_secret(stored: str | None) -> str | None:
    if stored is None or stored == "":
        return stored
    stored = str(stored)

    if not stored.startswith("enc$v1$"):
        return stored

    try:
        _, ver, nonce_hex, cipher_hex = stored.split("$", 3)
        if ver != "v1":
            return stored
        key = _get_encryption_key()
        nonce = bytes.fromhex(nonce_hex)
        cipher = bytes.fromhex(cipher_hex)
        return _xor_crypt(cipher, key, nonce).decode("utf-8")
    except (ValueError, TypeError):
        return stored


def is_encrypted(value) -> bool:
    return isinstance(value, str) and value.startswith("enc$v1$")
