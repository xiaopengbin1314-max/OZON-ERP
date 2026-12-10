"""统一 AI 提供商配置。

沿用旧 backend/data/ai_models.json 文件，兼容已有明文 API Key；新写入的 Key
使用 GEEKOZON_SECRET_KEY 加密。类目匹配、AI 撰写与图片生成均从这里读取。
"""
from __future__ import annotations

import hashlib
import json
import re
import time
from datetime import datetime
from threading import RLock
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from .security import decrypt_secret, encrypt_secret
from ..core.config import BACKEND_DIR

CONFIG_PATH = BACKEND_DIR / "data" / "ai_models.json"
_CONFIG_LOCK = RLock()
CATALOG_IMPORT_LIMIT = 500
TEXT_PROTOCOLS = ("auto", "chat_completions", "responses")


def normalize_text_protocol(value: Any) -> str:
    if value not in TEXT_PROTOCOLS:
        raise ValueError("文本 / 读图协议仅支持自动、Chat Completions 或 Responses API。")
    return value


def _stored_text_protocol(provider: dict[str, Any]) -> str:
    return normalize_text_protocol(provider.get("api_protocol", "auto"))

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


# 分用途模型槽位：text=文本生成（标题/描述/属性/富内容），image=生图，video=视频
# 槽位值为 "default"（跟随 active_provider）或具体 provider key。
PURPOSES: tuple[str, ...] = ("text", "image", "video", "vision")


def _normalize_purposes(config: dict[str, Any]) -> bool:
    """补齐/修正 purposes 槽位（老配置无此字段时迁移），返回是否发生变化。"""
    providers = config.get("providers") or {}
    purposes = config.setdefault("purposes", {})
    changed = False
    for slot in PURPOSES:
        value = purposes.get(slot)
        fallback = "off" if slot == "vision" else "default"
        if not isinstance(value, str) or (value != fallback and value not in providers):
            purposes[slot] = fallback
            changed = True
    # 清掉未知槽位
    for slot in list(purposes.keys()):
        if slot not in PURPOSES:
            purposes.pop(slot, None)
            changed = True
    return changed


def _default_config() -> dict[str, Any]:
    return {"active_provider": "deepseek", "purposes": {slot: "off" if slot == "vision" else "default" for slot in PURPOSES}, "providers": _copy(PRESETS), "updated_at": datetime.now().isoformat()}


class ModelConfigReadError(RuntimeError):
    """The existing model config could not be read or parsed."""


def _load_config(*, persist_repairs: bool = True, strict: bool = False) -> dict[str, Any]:
    with _CONFIG_LOCK:
        try:
            config = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            if (not isinstance(config, dict) or not isinstance(config.get("providers", {}), dict)
                    or any(not isinstance(p, dict) for p in config.get("providers", {}).values())
                    or not isinstance(config.get("purposes", {}), dict)):
                raise ValueError("Invalid model configuration")
        except FileNotFoundError:
            config = _default_config()
            if persist_repairs:
                _save_config(config)
            return config
        except (OSError, ValueError) as exc:
            if strict:
                raise ModelConfigReadError("模型配置暂时读取失败，原有配置未改动。") from exc
            return _default_config()
        config.setdefault("providers", {})
        changed = False
        for key, preset in PRESETS.items():
            if key not in config["providers"]:
                config["providers"][key] = _copy(preset)
                changed = True
        config.setdefault("active_provider", "deepseek")
        if _normalize_purposes(config):
            changed = True
        if changed and persist_repairs:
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


def get_ai_config(purpose: str = "text") -> dict[str, Any]:
    """按用途取生效模型配置：purpose 槽位指向 default 或失效时回退 active_provider。"""
    config = _load_config()
    providers = config.get("providers") or {}
    slot_value = (config.get("purposes") or {}).get(purpose)
    if purpose == "vision" and slot_value not in providers:
        return {"provider": "off", "purpose": purpose, "name": "", "api_key": "", "base_url": "", "model": "", "api_protocol": "auto"}
    key = slot_value if slot_value and slot_value != "default" and slot_value in providers else config.get("active_provider", "deepseek")
    provider = providers.get(key, {})
    if not provider or not provider.get("enabled", True):
        return {"provider": key, "purpose": purpose, "name": "", "api_key": "", "base_url": "", "model": "", "api_protocol": "auto"}
    return {"provider": key, "purpose": purpose, "name": provider.get("name", ""), "api_key": _plain_key(provider.get("api_key")), "base_url": provider.get("base_url", ""), "model": provider.get("model", ""), "api_protocol": _stored_text_protocol(provider)}


def get_purposes_summary() -> dict[str, dict[str, Any]]:
    """模型用途概览。读图默认关闭，不继承文本或生图模型。"""
    return _purposes_summary(_load_config())


def _purposes_summary(config: dict[str, Any]) -> dict[str, dict[str, Any]]:
    providers = config.get("providers") or {}
    active = config.get("active_provider", "deepseek")
    result: dict[str, dict[str, Any]] = {}
    for slot in PURPOSES:
        value = (config.get("purposes") or {}).get(slot) or "default"
        if slot == "vision" and value not in providers:
            result[slot] = {"provider": "off", "resolved_provider": "", "name": "", "model": "", "has_key": False, "enabled": False, "configured": False}
            continue
        key = active if value == "default" or value not in providers else value
        provider = providers.get(key, {})
        has_key = bool(_plain_key(provider.get("api_key")))
        enabled = bool(provider and provider.get("enabled", True))
        result[slot] = {
            "provider": value if value in providers else "default",
            "resolved_provider": key,
            "name": provider.get("name", "") or key,
            "model": provider.get("model", ""),
            "has_key": has_key,
            "enabled": enabled,
            "configured": bool(enabled and has_key and provider.get("base_url") and provider.get("model")),
        }
    return result


def _capability_labels(value: Any) -> list[str]:
    return [slot for slot in PURPOSES if slot in value] if isinstance(value, list) else []


def _public_config(config: dict[str, Any]) -> dict[str, Any]:
    providers: dict[str, Any] = {}
    for key, provider in (config.get("providers") or {}).items():
        plain = _plain_key(provider.get("api_key"))
        providers[key] = {
            "name": provider.get("name", ""), "api_key": _mask_key(plain), "has_key": bool(plain),
            "base_url": provider.get("base_url", ""), "model": provider.get("model", ""),
            "enabled": provider.get("enabled", True), "description": provider.get("description", ""),
            "capabilities": _capability_labels(provider.get("capabilities")), "api_protocol": _stored_text_protocol(provider),
        }
    return {"active_provider": config.get("active_provider", "deepseek"), "purposes": _purposes_summary(config),
            "providers": providers, "updated_at": config.get("updated_at", "")}


def get_all_config() -> dict[str, Any]:
    # Model cards and bindings must come from the very same read; GET never modifies the file.
    return _public_config(_load_config(persist_repairs=False, strict=True))


def update_provider(provider_key: str, data: dict[str, Any]) -> dict[str, Any]:
    with _CONFIG_LOCK:
        key = provider_key.strip()
        if not key or key == "off":
            raise ValueError("请输入有效的提供商标识")
        protocol = normalize_text_protocol(data["api_protocol"]) if "api_protocol" in data else None
        tags = data.get("capabilities")
        if "capabilities" in data and (not isinstance(tags, list) or len(tags) > len(PURPOSES)
                or any(tag not in PURPOSES for tag in tags)):
            raise ValueError("能力标签仅支持文本、读图、生图和视频。")
        config = _load_config(persist_repairs=False, strict=True)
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
        if "capabilities" in data:
            provider["capabilities"] = _capability_labels(tags)
        if protocol is not None:
            provider["api_protocol"] = protocol
        new_key = str(data.get("api_key") or "").strip()
        if new_key and new_key != "********":
            provider["api_key"] = encrypt_secret(new_key)
        _save_config(config)
        return _public_config(config)


def set_active_provider(provider_key: str, purpose: str | None = None) -> dict[str, Any]:
    """Save a purpose binding or the global default and return the saved public snapshot."""
    with _CONFIG_LOCK:
        config = _load_config(persist_repairs=False, strict=True)
        if purpose not in (*PURPOSES, None, "", "default"):
            raise ValueError(f"未知模型用途 {purpose}（可选: {'/'.join(PURPOSES)} 或留空=全局默认）")
        if purpose == "vision" and provider_key == "default":
            raise ValueError("读图请单独指定模型，或设为关闭。")
        reset = (purpose == "vision" and provider_key == "off") or (
            purpose in PURPOSES and purpose != "vision" and provider_key == "default"
        )
        if not reset and provider_key not in (config.get("providers") or {}):
            raise ValueError(f"提供商 {provider_key} 不存在")
        if purpose in PURPOSES:
            config["purposes"][purpose] = provider_key
        else:
            config["active_provider"] = provider_key
        _save_config(config)
        return _public_config(config)


def delete_provider(provider_key: str) -> dict[str, Any]:
    with _CONFIG_LOCK:
        if provider_key in PRESETS:
            raise ValueError(f"内置提供商 {provider_key} 不可删除")
        config = _load_config(persist_repairs=False, strict=True)
        if config.get("active_provider") == provider_key:
            config["active_provider"] = "deepseek"
        (config.get("providers") or {}).pop(provider_key, None)
        # 引用了已删除提供商的槽位回退为跟随默认
        purposes = config.setdefault("purposes", {})
        for slot in PURPOSES:
            if purposes.get(slot) == provider_key:
                purposes[slot] = "off" if slot == "vision" else "default"
        _save_config(config)
        return _public_config(config)


def normalize_catalog_base(value: str) -> str:
    """Normalize an HTTP(S) API prefix, or a pasted OpenAI-compatible endpoint."""
    value = value.strip()
    error = '请填写 HTTP 或 HTTPS 的 API 地址，且地址中不要带用户名、密码、查询参数或片段。'
    if not value or len(value) > 2048 or any(not (33 <= ord(c) <= 126) or c in "\\?#" for c in value):
        raise ValueError(error)
    try:
        parts = urlsplit(value)
        host, port = parts.hostname, parts.port
    except ValueError:
        raise ValueError(error) from None
    if parts.scheme not in ('http', 'https') or not host or parts.username is not None or port == 0:
        raise ValueError(error)
    if not re.fullmatch(r'[a-z0-9._:-]+', host):
        raise ValueError(error)
    path = parts.path.rstrip('/')
    for suffix in ('/chat/completions', '/responses', '/models'):
        if path.endswith(suffix):
            path = path.removesuffix(suffix).rstrip('/')
            break
    authority = f'[{host}]' if ':' in host else host
    if port is not None and port != (443 if parts.scheme == 'https' else 80):
        authority += f':{port}'
    return urlunsplit((parts.scheme, authority, path, '', ''))


def validate_catalog_key(value: str) -> str:
    value = value.strip()
    if not value or value == '********' or len(value) > 4096 or any(not (33 <= ord(c) <= 126) for c in value):
        raise ValueError('请填写完整的 API Key，且不要包含空格或换行。')
    return value


def validate_catalog_model_id(value: Any) -> str:
    if not isinstance(value, str) or not 0 < len(value) <= 256 or not value.isprintable() or value != value.strip():
        raise ValueError('模型 ID 无效，请重新获取列表后选择。')
    return value


def _catalog_model_ids(config: dict[str, Any], base_url: str) -> set[str]:
    ids: set[str] = set()
    for provider in config['providers'].values():
        try:
            same_base = normalize_catalog_base(str(provider.get('base_url') or '')) == base_url
        except ValueError:
            continue
        model_id = str(provider.get('model') or '').strip()
        if same_base and model_id:
            ids.add(model_id)
    return ids


def configured_catalog_model_ids(base_url: str) -> set[str]:
    return _catalog_model_ids(_load_config(persist_repairs=False), normalize_catalog_base(base_url))


def import_catalog_models(base_url: str, api_key: str, model_ids: list[str]) -> dict[str, int]:
    """Add selected models in one write without changing existing models or purpose slots."""
    base_url = normalize_catalog_base(base_url)
    api_key = validate_catalog_key(api_key)
    if not 1 <= len(model_ids) <= CATALOG_IMPORT_LIMIT:
        raise ValueError(f'请选择 1–{CATALOG_IMPORT_LIMIT} 个模型。')
    selected = list(dict.fromkeys(validate_catalog_model_id(value) for value in model_ids))
    if any(value == api_key or (len(api_key) >= 8 and api_key in value) for value in selected):
        raise ValueError('模型 ID 无效，请重新获取列表后选择。')
    with _CONFIG_LOCK:
        config = _load_config(persist_repairs=False, strict=True)
        providers = config['providers']
        already = _catalog_model_ids(config, base_url)
        pending = [model for model in selected if model not in already]
        if pending:
            encrypted = encrypt_secret(api_key)
            for model in pending:
                stem = 'catalog-' + hashlib.sha256(f'{base_url}\n{model}'.encode('utf-8')).hexdigest()[:24]
                key = stem
                suffix = 2
                while key in providers:
                    key = f'{stem}-{suffix}'
                    suffix += 1
                providers[key] = {
                    'name': model, 'api_key': encrypted, 'base_url': base_url,
                    'model': model, 'enabled': True, 'description': '',
                }
            _save_config(config)
    return {'added': len(pending), 'skipped': len(selected) - len(pending)}


def test_provider_connection(provider_key: str, api_key: str = "", base_url: str = "", model: str = "",
                             api_protocol: str | None = None) -> dict[str, Any]:
    from .ai_protocol import complete

    if not (api_key and base_url and model) or api_protocol is None:
        config = _load_config(persist_repairs=False, strict=True)
        provider = (config.get("providers") or {}).get(provider_key, {})
        api_key = api_key or _plain_key(provider.get("api_key"))
        base_url = base_url or provider.get("base_url", "")
        model = model or provider.get("model", "")
        if api_protocol is None:
            api_protocol = _stored_text_protocol(provider)
    if not api_key:
        return {"success": False, "message": "API Key 未配置", "latency_ms": 0}
    if not base_url or not model:
        return {"success": False, "message": "Base URL 或模型名称未配置", "latency_ms": 0}
    started = time.monotonic()
    try:
        result = complete(
            {"api_key": api_key, "base_url": base_url, "model": model, "api_protocol": api_protocol},
            [{"role": "user", "content": '请仅回复 ok'}], max_tokens=1024 if api_protocol != "chat_completions" else 16,
            temperature=0, timeout=25,
        )
    except RuntimeError as exc:
        return {"success": False, "message": str(exc), "latency_ms": int((time.monotonic() - started) * 1000)}
    label = "Responses API" if result.protocol == "responses" else "Chat Completions"
    return {
        "success": True, "message": f"{label} 连接成功，模型返回: {result.text.replace(api_key, '[REDACTED]')[:50]!r}",
        "latency_ms": int((time.monotonic() - started) * 1000), "model": result.model, "api_protocol": result.protocol,
    }
