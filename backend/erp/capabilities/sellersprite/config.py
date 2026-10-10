"""卖家精灵凭据配置。

独立于 AI 模型配置：写 `backend/data/sellersprite.json`，Key 走 `shared.security`
加密，读取时解密；对外只暴露掩码后的 Key，绝不返回明文、绝不写日志。
"""
from __future__ import annotations

import json
from datetime import datetime
from typing import Any

from ...core.config import BACKEND_DIR
from ...shared.security import decrypt_secret, encrypt_secret

CONFIG_PATH = BACKEND_DIR / "data" / "sellersprite.json"

DEFAULT_CONFIG: dict[str, Any] = {
    "enabled": False,
    # 通道：api = 官方 REST；mcp = 官方/自建 MCP Server
    "channel": "api",
    "api": {
        "base_url": "https://api.sellersprite.com",
        "api_key": "",
        "timeout_seconds": 30,
    },
    "mcp": {
        # 支持 stdio（本地进程）与 http（远程 MCP Server）两种启动方式
        "transport": "http",
        "url": "",
        "command": "",
        "args": [],
        "env": {},
        "timeout_seconds": 30,
    },
}


def _deep_merge(base: dict[str, Any], incoming: dict[str, Any]) -> dict[str, Any]:
    result = json.loads(json.dumps(base, ensure_ascii=False))
    for key, value in (incoming or {}).items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = value
    return result


def load_config(*, with_secrets: bool = False) -> dict[str, Any]:
    """读取配置。默认返回掩码后的 Key，只有调用方显式要求时才解密。"""
    if CONFIG_PATH.exists():
        try:
            raw = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            raw = {}
    else:
        raw = {}
    config = _deep_merge(DEFAULT_CONFIG, raw)

    stored_key = ((config.get("api") or {}).get("api_key")) or ""
    plain_key = decrypt_secret(stored_key) or ""
    config["api"]["api_key"] = plain_key if with_secrets else _mask(plain_key)
    config["api"]["has_key"] = bool(plain_key)
    return config


def save_config(patch: dict[str, Any]) -> dict[str, Any]:
    """保存配置。传入的 api_key 若为掩码值（含 ****）则保留原 Key 不变。"""
    current = load_config(with_secrets=True)
    incoming = dict(patch or {})

    api_patch = dict(incoming.get("api") or {})
    new_key = api_patch.get("api_key")
    if new_key:
        if "****" in str(new_key):
            api_patch.pop("api_key")  # 掩码值 = 前端回显的占位，不覆盖真实 Key
        else:
            api_patch["api_key"] = encrypt_secret(str(new_key).strip())
    elif new_key == "":
        api_patch.pop("api_key")  # 空串同样视为"不修改"，清空请用 clear_api_key

    incoming["api"] = api_patch
    merged = _deep_merge(current, incoming)
    merged["updated_at"] = datetime.now().isoformat(sep=" ", timespec="seconds")

    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    temporary = CONFIG_PATH.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(merged, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(CONFIG_PATH)
    return load_config()


def clear_api_key() -> dict[str, Any]:
    if CONFIG_PATH.exists():
        try:
            raw = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            raw = {}
        (raw.get("api") or {}).pop("api_key", None)
        CONFIG_PATH.write_text(json.dumps(raw, ensure_ascii=False, indent=2), encoding="utf-8")
    return load_config()


def _mask(key: str) -> str:
    if not key:
        return ""
    if len(key) <= 8:
        return "*" * len(key)
    return key[:4] + "****" + key[-4:]
