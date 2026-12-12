"""生图技能（image_generation）。

复用既有实现，不重复造轮子：
- 生成：`erp.modules.media.ai_image.generate_images`（OpenAI 兼容 /images/generations → 落 gallery_assets）
- 后处理：`erp.modules.media.image_engine`（水印 / 缩放 / 像素扰动）

能力层只负责：暴露统一契约、真实健康探测、标准化调用结果。
"""
from __future__ import annotations

import time
from typing import Any

from ...shared import ai_config
from ..contracts import CapabilityDescriptor, CapabilityError, CapabilityHealth

# 生图模型名可能来自 ai_config 之外的自定义 provider，这里给出兜底
OPTIONAL_IMAGE_MODEL_HINT = "gpt-image-1"


class ImageGenerationPort:
    """生图能力实现。"""

    descriptor = CapabilityDescriptor(
        key="image_generation",
        name="AI 生图 / 重绘技能",
        category="内容生成",
        version="1.0.0",
        description=(
            "调用 OpenAI 兼容图片模型生成商品主图、细节图与 SKU 图；"
            "生成结果自动登记到图库，可追溯 prompt 与模型；支持以既有图为输入的重绘。"
        ),
        channels=("API", "Worker"),
        upstream=("catalog", "selection", "template"),
        downstream=("listing", "publish"),
        inputs=(
            "prompt（图片描述，来自模板或人工改写）",
            "size（1024x1024 / 1536x1024 / 1024x1536）",
            "count（单次 1~4 张）",
            "reference_image（可选，同款参考图字节）",
        ),
        outputs=(
            "图库素材列表（asset_id / url / filename）",
            "实际使用的模型名",
            "单张耗时与失败原因",
        ),
        meta={
            "provider": "OpenAI 兼容 /images/generations 或 /images/edits",
            "config_source": "shared.ai_config（模型管理页维护）",
            "fallback_model": OPTIONAL_IMAGE_MODEL_HINT,
            "reuses": "modules/media/ai_image.py + image_engine.py",
        },
    )

    # ---------- 健康探测 ----------
    def probe(self) -> CapabilityHealth:
        """检查图片生成配置，此处不消耗模型额度。"""
        started = time.time()
        try:
            config = ai_config.get_ai_config("image")
        except Exception as exc:  # noqa: BLE001
            return CapabilityHealth(state="unavailable", detail=f"读取 AI 配置失败: {exc}")

        model = (config.get("model") or "").strip()
        if not all([config.get("api_key"), config.get("base_url"), model]):
            return CapabilityHealth(
                state="unconfigured",
                detail="在系统设置 → 模型管理 → 图片用途配置支持生图的 API 和模型。",
            )
        if model.lower().startswith("deepseek"):
            return CapabilityHealth(
                state="unconfigured",
                detail=f"图片用途当前指向 {model}，请换成支持 /images/generations 的图片模型。",
            )
        latency = int((time.time() - started) * 1000)
        return CapabilityHealth(
            state="ready",
            detail=f"图片用途已配置 {config.get('provider')} / {model}（未发起生图验证）",
            latency_ms=latency,
        )

    # ---------- 调用 ----------
    def generate(
        self,
        session: Any,
        prompt: str,
        *,
        size: str = "1024x1024",
        count: int = 1,
        model: str = "",
        reference_image: bytes | None = None,
    ) -> dict[str, Any]:
        """生成图片并入库；失败抛 CapabilityError（带可重试标记）。"""
        # 延迟导入：避免能力层在启动期反向依赖业务模块
        from ...modules.media import ai_image

        started = time.time()
        try:
            assets, used_model = ai_image.generate_images(
                session, prompt, size=size, count=count, model=model,
                **({"reference_image": reference_image} if reference_image is not None else {})
            )
        except ai_image.AIImageError as exc:
            retryable = "连接失败" in str(exc) or "HTTP 5" in str(exc)
            raise CapabilityError(str(exc), kind="image_generation_error", retryable=retryable) from exc
        return {
            "assets": assets,
            "model": used_model,
            "count": len(assets),
            "elapsed_ms": int((time.time() - started) * 1000),
            "prompt": prompt,
        }


image_generation_port = ImageGenerationPort()
