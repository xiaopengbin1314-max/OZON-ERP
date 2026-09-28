"""统一 AI 提供商配置。

沿用旧 backend/data/ai_models.json 文件，兼容已有明文 API Key；新写入的 Key
使用 GEEKOZON_SECRET_KEY 加密。类目匹配、AI 撰写与图片生成均从这里读取。
"""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from datetime import datetime
from typing import Any

from .security import decrypt_secret, encrypt_secret
from ..core.config import BACKEND_DIR

CONFIG_PATH = BACKEND_DIR / "data" / "ai_models.json"

# 多数中转/代理站前面挂了 Cloudflare，会拒绝没有 User-Agent 的请求
# （响应 `error code: 1010`），表现为「测试连接失败」但 Key 其实是好的。
# 这里统一带上浏览器标识，与浏览器里手动调用等价。
AI_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)


def ai_request_headers(api_key: str) -> dict[str, str]:
    """AI 接口的通用请求头（含 Cloudflare 放行所需的 UA）。"""
    return {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {api_key}",
        "User-Agent": AI_USER_AGENT,
        "Accept": "application/json",
    }


PRESETS: dict[str, dict[str, Any]] = {
    "deepseek": {"name": "DeepSeek", "api_key": "", "base_url": "https://api.deepseek.com/v1", "model": "deepseek-chat", "enabled": True, "description": "深度求索 - 性价比高，中文理解强"},
    "qwen": {"name": "通义千问", "api_key": "", "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1", "model": "qwen-plus", "enabled": True, "description": "阿里云通义千问 - 国内访问稳定"},
    "openai": {"name": "OpenAI", "api_key": "", "base_url": "https://api.openai.com/v1", "model": "gpt-4o-mini", "enabled": False, "description": "OpenAI GPT 系列"},
    "custom": {"name": "自定义", "api_key": "", "base_url": "", "model": "", "enabled": False, "description": "任何 OpenAI 兼容接口"},
}


def _copy(value: Any) -> Any:
    return json.loads(json.dumps(value, ensure_ascii=False))


def _default_config() -> dict[str, Any]:
    return {"active_provider": "deepseek", "providers": _copy(PRESETS), "updated_at": datetime.now().isoformat()}


def _load_config() -> dict[str, Any]:
    if not CONFIG_PATH.exists():
        config = _default_config()
        _save_config(config)
        return config
    try:
        config = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return _default_config()
    config.setdefault("providers", {})
    changed = False
    for key, preset in PRESETS.items():
        if key not in config["providers"]:
            config["providers"][key] = _copy(preset)
            changed = True
    config.setdefault("active_provider", "deepseek")
    if changed:
        _save_config(config)
    return config


def _save_config(config: dict[str, Any]) -> None:
    config["updated_at"] = datetime.now().isoformat()
    temporary = CONFIG_PATH.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(CONFIG_PATH)


def _plain_key(value: str | None) -> str:
    return decrypt_secret(value) or ""


def _mask_key(key: str) -> str:
    if not key:
        return ""
    if len(key) <= 8:
        return "*" * len(key)
    return key[:4] + "****" + key[-4:]


def get_ai_config() -> dict[str, Any]:
    config = _load_config()
    key = config.get("active_provider", "deepseek")
    provider = (config.get("providers") or {}).get(key, {})
    if not provider or not provider.get("enabled", True):
        return {"provider": key, "name": "", "api_key": "", "base_url": "", "model": ""}
    return {"provider": key, "name": provider.get("name", ""), "api_key": _plain_key(provider.get("api_key")), "base_url": provider.get("base_url", ""), "model": provider.get("model", "")}


def get_all_config() -> dict[str, Any]:
    config = _load_config()
    providers: dict[str, Any] = {}
    for key, provider in (config.get("providers") or {}).items():
        plain = _plain_key(provider.get("api_key"))
        providers[key] = {"name": provider.get("name", ""), "api_key": _mask_key(plain), "base_url": provider.get("base_url", ""), "model": provider.get("model", ""), "enabled": provider.get("enabled", True), "description": provider.get("description", ""), "has_key": bool(plain)}
    return {"active_provider": config.get("active_provider", "deepseek"), "providers": providers, "updated_at": config.get("updated_at", "")}


def update_provider(provider_key: str, data: dict[str, Any]) -> None:
    key = provider_key.strip()
    if not key:
        raise ValueError("提供商标识不能为空")
    config = _load_config()
    providers = config.setdefault("providers", {})
    if key not in providers:
        providers[key] = {"name": data.get("name") or key, "api_key": "", "base_url": "", "model": "", "enabled": True, "description": data.get("description", "")}
    provider = providers[key]
    for field in ("name", "description"):
        if field in data:
            provider[field] = str(data[field] or "")
    for field in ("base_url", "model"):
        if field in data:
            provider[field] = str(data[field] or "").strip()
    if "enabled" in data:
        provider["enabled"] = bool(data["enabled"])
    new_key = str(data.get("api_key") or "").strip()
    if new_key and new_key != "********":
        provider["api_key"] = encrypt_secret(new_key)
    _save_config(config)


def set_active_provider(provider_key: str) -> None:
    config = _load_config()
    if provider_key not in (config.get("providers") or {}):
        raise ValueError(f"提供商 {provider_key} 不存在")
    config["active_provider"] = provider_key
    _save_config(config)


def delete_provider(provider_key: str) -> None:
    if provider_key in PRESETS:
        raise ValueError(f"内置提供商 {provider_key} 不可删除")
    config = _load_config()
    if config.get("active_provider") == provider_key:
        config["active_provider"] = "deepseek"
    (config.get("providers") or {}).pop(provider_key, None)
    _save_config(config)


def test_provider_connection(provider_key: str, api_key: str = "", base_url: str = "", model: str = "") -> dict[str, Any]:
    if not (api_key and base_url and model):
        config = _load_config()
        provider = (config.get("providers") or {}).get(provider_key, {})
        api_key = api_key or _plain_key(provider.get("api_key"))
        base_url = base_url or provider.get("base_url", "")
        model = model or provider.get("model", "")
    if not api_key:
        return {"success": False, "message": "API Key 未配置", "latency_ms": 0}
    if not base_url or not model:
        return {"success": False, "message": "Base URL 或模型名称未配置", "latency_ms": 0}
    request = urllib.request.Request(
        base_url.rstrip("/") + "/chat/completions",
        data=json.dumps({"model": model, "messages": [{"role": "user", "content": '回复"ok"两个字'}], "max_tokens": 10, "temperature": 0}).encode("utf-8"),
        headers=ai_request_headers(api_key),
    )
    started = time.time()
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            payload = json.loads(response.read().decode("utf-8"))
        return {"success": True, "message": f"连接成功，模型返回: {str(payload.get('choices', [{}])[0].get('message', {}).get('content', ''))[:50]!r}", "latency_ms": int((time.time() - started) * 1000), "model": payload.get("model", model)}
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")[:300]
        if exc.code == 403 and "1010" in body:
            message = (
                "HTTP 403: 被中转站的安全策略拦截（Cloudflare error 1010）。"
                "该提示通常说明请求缺少浏览器标识或站点限制了服务端调用；"
                "若刚更新过后端仍出现，请检查该站点是否只允许浏览器访问。"
            )
        else:
            message = f"HTTP {exc.code}: {body or exc.reason}"
        return {"success": False, "message": message, "latency_ms": int((time.time() - started) * 1000)}
    except Exception as exc:
        return {"success": False, "message": f"连接失败: {exc}", "latency_ms": int((time.time() - started) * 1000)}
