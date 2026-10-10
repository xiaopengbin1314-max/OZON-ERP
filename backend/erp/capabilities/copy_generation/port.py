"""文案生成技能（copy_generation）。

在既有 `shared.ai_service.generate` 之上补齐平台所需的内容形态：
标题（中/英）、五点卖点、长描述、关键词。提示词模板可后续存入
`product_templates.title_prompt` 等字段，由 listing 模块传入覆盖。
"""
from __future__ import annotations

import time
from typing import Any

from ...shared import ai_config, ai_service
from ..contracts import CapabilityDescriptor, CapabilityError, CapabilityHealth

# 本能力支持的内容类型 → 落库 kind 的映射
SUPPORTED_KINDS = ("title", "bullets", "description", "keywords")

_BULLETS_SYSTEM = (
    "你是跨境电商 Listing 文案专家。请输出 5 条商品卖点（五点描述），"
    "每条以「• 」开头，聚焦材质、功能、场景、尺寸、售后，不要编造参数。"
)
_DESCRIPTION_SYSTEM = (
    "你是跨境电商 Listing 文案专家。请输出结构化的长描述，"
    "包含产品亮点、规格参数、使用场景与包装清单；不要编造未提供的参数。"
)


class CopyGenerationPort:
    """文案能力实现（标题 / 五点 / 长描述 / 关键词）。"""

    descriptor = CapabilityDescriptor(
        key="copy_generation",
        name="AI 文案生成技能（标题/五点/长描述/关键词）",
        category="内容生成",
        version="1.0.0",
        description=(
            "基于商品属性、竞品信息与关键词，生成 Listing 标题（中/英）、五点卖点、"
            "长描述与搜索关键词；提示词模板可配置，产物带来源与版本可追溯。"
        ),
        channels=("API", "Worker"),
        upstream=("catalog", "selection", "sellersprite", "template"),
        downstream=("listing",),
        inputs=(
            "kind（title / bullets / description / keywords）",
            "text（商品信息、属性、竞品信息、关键词）",
            "language（zh / en / ru …）",
            "platform（ozon / temu …）",
            "prompt_override（可选，来自商品模板）",
        ),
        outputs=(
            "content（生成文本）",
            "provider / model（可追溯）",
            "耗时",
        ),
        meta={
            "provider": "OpenAI 兼容 /chat/completions",
            "config_source": "shared.ai_config（模型管理页维护）",
            "reuses": "shared/ai_service.py",
            "kinds": list(SUPPORTED_KINDS),
        },
    )

    def probe(self) -> CapabilityHealth:
        started = time.time()
        try:
            config = ai_config.get_ai_config()
        except Exception as exc:  # noqa: BLE001
            return CapabilityHealth(state="unavailable", detail=f"读取 AI 配置失败: {exc}")

        api_key = (config or {}).get("api_key")
        base_url = (config or {}).get("base_url") or ""
        model = (config or {}).get("model") or ""
        if not api_key or not base_url or not model:
            return CapabilityHealth(
                state="unconfigured",
                detail="未配置文案模型（系统设置 → 模型管理）",
            )
        return CapabilityHealth(
            state="ready",
            detail=f"已配置文案模型 {model}",
            latency_ms=int((time.time() - started) * 1000),
        )

    def generate(
        self,
        kind: str,
        text: str,
        *,
        language: str = "zh",
        platform: str = "ozon",
        prompt_override: str = "",
    ) -> dict[str, Any]:
        if kind not in SUPPORTED_KINDS:
            raise CapabilityError(
                f"不支持的文案类型: {kind}（允许 {', '.join(SUPPORTED_KINDS)}）",
                kind="invalid_request",
            )
        started = time.time()
        try:
            content = self._call(kind, text, language=language, platform=platform,
                                 prompt_override=prompt_override)
        except Exception as exc:  # noqa: BLE001
            message = str(exc)
            retryable = "连接失败" in message or "HTTP 5" in message or "超时" in message
            raise CapabilityError(message, kind="copy_generation_error", retryable=retryable) from exc

        config = ai_config.get_ai_config() or {}
        return {
            "kind": kind,
            "content": content,
            "language": language,
            "provider": config.get("provider", ""),
            "model": config.get("model", ""),
            "prompt_override": bool(prompt_override),
            "elapsed_ms": int((time.time() - started) * 1000),
        }

    def _call(self, kind: str, text: str, *, language: str, platform: str,
              prompt_override: str) -> str:
        """优先用自定义提示词；否则复用 shared.ai_service 的内置提示词。"""
        if prompt_override:
            return self._call_with_prompt(prompt_override, text, language=language)

        if kind in ("title", "keywords", "description"):
            return ai_service.generate(kind, text, {"platform": platform, "language": language})

        # 五点描述：ai_service 尚无该类型，这里用同一条通道 + 专用系统提示词
        return self._call_with_prompt(_BULLETS_SYSTEM, text, language=language)

    @staticmethod
    def _call_with_prompt(system_prompt: str, text: str, *, language: str) -> str:
        """直接走 OpenAI 兼容 chat/completions，复用 ai_config 的鉴权与 UA。"""
        import json
        import urllib.error
        import urllib.request

        config = ai_config.get_ai_config() or {}
        api_key = config.get("api_key")
        base_url = (config.get("base_url") or "").rstrip("/")
        model = config.get("model") or ""
        if not api_key or not base_url or not model:
            raise RuntimeError("AI 模型未配置")

        lang_text = {"zh": "中文", "en": "英语", "ru": "俄语"}.get(language, language)
        payload = {
            "model": model,
            "messages": [
                {"role": "system", "content": f"{system_prompt} 请用{lang_text}输出。"},
                {"role": "user", "content": text},
            ],
            "max_tokens": 2000,
            "temperature": 0.7,
        }
        request = urllib.request.Request(
            f"{base_url}/chat/completions",
            data=json.dumps(payload).encode("utf-8"),
            headers=ai_config.ai_request_headers(api_key),
        )
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                data = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")[:300]
            raise RuntimeError(f"AI API HTTP {exc.code}: {body}") from exc
        except urllib.error.URLError as exc:
            raise RuntimeError(f"AI API 连接失败: {exc.reason}") from exc

        result = (data.get("choices") or [{}])[0].get("message", {}).get("content", "").strip()
        if not result:
            raise RuntimeError("AI 未返回有效内容")
        return result


copy_generation_port = CopyGenerationPort();
