"""凭据本地保护。

说明：程序不使用系统钥匙串（避免引入 python3-keyring / D-Bus 依赖），
而是用「本机 machine-id + 当前用户」派生密钥，对 NAS 密码做加密后再写入
配置文件（权限 0600）。这能防止配置文件被随手复制后直接读出明文，
但无法防御同机同用户的 root 级读取。若需要更高安全性，可使用
``fnos-sync config server --password-stdin`` 从环境/管道注入密码，
或改用 NAS 上专为同步创建的独立账号。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import platform
import secrets
import struct

_PREFIX = "v1:"
_KDF_SALT = b"fnos-sync/secret-store/v1"
_ITERATIONS = 120_000


def _machine_id() -> bytes:
    for candidate in ("/etc/machine-id", "/var/lib/dbus/machine-id"):
        try:
            with open(candidate, "rb") as fh:
                data = fh.read().strip()
            if data:
                return data
        except OSError:
            continue
    # 兜底：主机名 + 用户 + 平台信息（重装系统后会变化，届时需重新输入密码）
    parts = [
        platform.node() or "",
        str(os.getuid() if hasattr(os, "getuid") else os.environ.get("USERNAME", "")),
        platform.platform(),
    ]
    return ("|".join(parts)).encode("utf-8", "replace")


def _derive_key() -> bytes:
    material = _KDF_SALT + b"|" + _machine_id()
    return hashlib.pbkdf2_hmac("sha256", material, _KDF_SALT, _ITERATIONS, dklen=32)


def _keystream(key: bytes, nonce: bytes, length: int) -> bytes:
    out = bytearray()
    counter = 0
    while len(out) < length:
        block = hmac.new(key, nonce + struct.pack(">Q", counter), hashlib.sha256).digest()
        out.extend(block)
        counter += 1
    return bytes(out[:length])


def encrypt(plain: str) -> str:
    """加密明文，返回可直接写入 JSON 的字符串。"""
    if plain is None:
        return ""
    data = str(plain).encode("utf-8")
    if not data:
        return ""
    key = _derive_key()
    nonce = secrets.token_bytes(16)
    stream = _keystream(key, nonce, len(data))
    cipher = bytes(a ^ b for a, b in zip(data, stream))
    tag = hmac.new(key, b"tag|" + nonce + cipher, hashlib.sha256).digest()[:16]
    return _PREFIX + base64.b64encode(nonce + tag + cipher).decode("ascii")


def decrypt(token: str) -> str:
    """解密；令牌无效或换机后返回空字符串（调用方应提示重新输入密码）。"""
    if not token:
        return ""
    if not token.startswith(_PREFIX):
        # 兼容手工写入的明文（不推荐）
        return token
    try:
        raw = base64.b64decode(token[len(_PREFIX) :].encode("ascii"), validate=True)
    except Exception:
        return ""
    if len(raw) < 32:
        return ""
    nonce, tag, cipher = raw[:16], raw[16:32], raw[32:]
    key = _derive_key()
    expect = hmac.new(key, b"tag|" + nonce + cipher, hashlib.sha256).digest()[:16]
    if not hmac.compare_digest(tag, expect):
        return ""
    stream = _keystream(key, nonce, len(cipher))
    return bytes(a ^ b for a, b in zip(cipher, stream)).decode("utf-8", "replace")


def is_encrypted(value: str) -> bool:
    return bool(value) and value.startswith(_PREFIX)
